"""Canonical CPS/NCL replay cannot silently change a production contract."""
import copy
import json
from types import SimpleNamespace

import pytest

from imaginery.store import atomic_json, digest
from imaginery.verification_context import sync, replay_context


def context_inputs(tmp_path):
    contract = {'intent': 'Keep the complete artifact and repair earlier causes',
                'requirements': [{'id': 'geometry', 'text': 'Measured geometry survives export',
                                  'source_ref': 'user:original'}],
                'gates': [{'id': 'source'}, {'id': 'consumer'}]}
    atomic_json(tmp_path / 'contract.json', contract)
    service = SimpleNamespace(store=SimpleNamespace(source={'id': 'project-one'}))
    state = {'loop_id': 'loop-one', 'status': 'needs_repair',
             'current_gate': 'source', 'failures': [{'id': 'failed-contact', 'status': 'open'}]}
    event = {'kind': 'final_check_failed', 'sequence': 1,
             'payload': {'observed_gap_m': 0.04, 'required_gap_m': 0.001,
                         'earliest_cause': 'source'}}
    event['event_hash'] = digest(event)
    return service, state, event


def test_replay_preserves_failure_and_idempotent_observation(tmp_path):
    service, state, event = context_inputs(tmp_path)
    first = sync(service, state, event, tmp_path)
    repeated = sync(service, state, event, tmp_path)
    assert repeated == first
    assert first['observed_event_count'] == first['ncl_version'] == 1
    assert first['model_calls_during_replay'] == 0
    result = replay_context(tmp_path)
    assert result['accepted_state']['verification']['reported_controller_status'] == 'needs_repair'
    assert result['accepted_state']['verification']['current_gate'] == 'source'
    retained = json.loads((tmp_path / 'cps_ncl_context.json').read_text())
    records = retained['cps']['kernel']['records']
    assert records['SourceUtteranceLog'][0]['payload'][0]['text'].startswith('Keep the complete artifact')
    assert records['VerificationRecord'][-1]['role'] == 'Verifier'
    assert records['VerificationRecord'][-1]['payload']['semantic_quality_certified'] is False
    assert records['ViolationSet'][-1]['payload']['items'][0]['status'] == 'open'


def test_late_repair_keeps_original_failure_and_goal(tmp_path):
    service, state, event = context_inputs(tmp_path)
    sync(service, state, event, tmp_path)
    repaired = copy.deepcopy(state)
    repaired.update(status='ready', current_gate='source')
    repair = {'kind': 'causal_repair', 'sequence': 2,
              'payload': {'failure_ids': ['failed-contact'], 'cause_gate_ids': ['source']},
              'previous_hash': event['event_hash']}
    repair['event_hash'] = digest(repair)
    second = sync(service, repaired, repair, tmp_path)
    assert second['ncl_version'] == 2
    context = json.loads((tmp_path / 'cps_ncl_context.json').read_text())
    events = context['ncl']['branches']['main']['events']
    assert events[0]['payload']['delta']['verification']['reported_controller_status'] == 'needs_repair'
    assert events[1]['payload']['delta']['verification']['reported_controller_status'] == 'ready'
    assert context['cps']['kernel']['records']['RepairContract'][-1]['payload']['protected_requirement_ids'] == ['geometry']


def test_modified_contract_or_history_is_rejected(tmp_path):
    service, state, event = context_inputs(tmp_path)
    sync(service, state, event, tmp_path)
    contract_path = tmp_path / 'contract.json'
    original = contract_path.read_bytes()
    contract = json.loads(original)
    contract['requirements'] = []
    atomic_json(contract_path, contract)
    with pytest.raises(ValueError, match='binding changed'):
        sync(service, state, event, tmp_path)
    contract_path.write_bytes(original)
    path = tmp_path / 'cps_ncl_context.json'
    context = json.loads(path.read_text())
    context['ncl']['branches']['main']['events'][0]['payload']['delta']['verification']['reported_controller_status'] = 'completed'
    atomic_json(path, context)
    with pytest.raises(ValueError, match='chain integrity'):
        replay_context(tmp_path)
