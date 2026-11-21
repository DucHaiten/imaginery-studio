"""Admission checks do not stand in for full product-scope execution evidence."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from imaginery.operation_status import result_exit_code
from imaginery.scope_wiring import bind_scope, open_inventory
from imaginery.service import StudioService
from imaginery.store import ProjectStore
from test_upgrade_contract_v051 import miniature


def binding(contract, index=0):
    row=contract['requirements'][index];rid=row['id']
    return {'id':rid,'definition_sha256':row['definition_sha256'],'producer':'fixture.make',
        'work':[{'operation':'fixture.make','args':{}}],
        'checks':[{'id':'check-'+rid,'operation':'fixture.inspect','args':{},
                   'assertions':[{'path':'vertices','equals':3}]}],
        'final_checks':[{'id':'consume-'+rid,'operation':'fixture.consume','args':{},
                         'assertions':[{'path':'vertices','equals':3}]}],
        'assertion_checks':[{'assertion_id':a['id'],'check_id':'check-'+rid,
                            'domain':domain,'observation_paths':['vertices']}
                           for a in row['assertions'] for domain in a['required_domains'] or ['actual']]}


def test_partial_binding_retains_all_original_obligations_and_resumes():
    contract=miniature(two=True,domains=('native','consumer'))
    plan,assessment=bind_scope([binding(contract)],contract=contract,
                               known_operations={'fixture.make','fixture.inspect','fixture.consume'})
    assert assessment['valid'] and not assessment['ready']
    assert assessment['open_ids']==['R_DEPENDENT']
    assert plan['requirements']==open_inventory(contract)['requirements']
    assert plan['gates'][1]['depends_on']==['scope-R_MESH']
    completed,admission=bind_scope([binding(contract,1)],contract=contract,base_plan=plan)
    assert admission['ready'] and not admission['open_ids']
    assert completed['gates'][0]==plan['gates'][0]
    assert plan['requirement_bindings'][1]['state']=='open'
    assert all(r['state']=='implemented' for r in completed['requirement_bindings'])


def test_binding_rejects_missing_domains_unknown_operations_and_forward_results():
    contract=miniature(two=True,domains=('native','consumer'))
    row=binding(contract);row['assertion_checks'].pop()
    with pytest.raises(ValueError,match='WEAKENED_PROOF_DOMAIN'):
        bind_scope([row],contract=contract)
    with pytest.raises(ValueError,match='Unknown executable operation'):
        bind_scope([binding(contract)],contract=contract,known_operations={'fixture.inspect'})
    row=binding(contract);row['work'][0]['args']['input']={'$result':'scope-R_DEPENDENT.output'}
    with pytest.raises(ValueError,match='has not run'):
        bind_scope([row],contract=contract)
    row=binding(contract);row['definition_sha256']='0'*64
    with pytest.raises(ValueError,match='original definition hash'):
        bind_scope([row],contract=contract)


def test_external_binding_requires_its_original_identity_and_an_actual_named_check():
    contract=miniature(external=True)
    unit=contract['requirements'][0]['external_prerequisites'][0]
    from imaginery.upgrade_contract import _digest
    external={'id':unit['key'],'source_id':unit['source_id'],'definition_sha256':_digest(unit),
              'check_ids':['check-R_MESH']}
    plan,assessment=bind_scope([binding(contract)],contract=contract)
    assert not assessment['ready'] and assessment['open_external_prerequisites']==[unit['key']]
    _,assessment=bind_scope([], [external], contract=contract,base_plan=plan)
    assert assessment['ready']
    changed=deepcopy(external);changed['check_ids']=['nonexistent-check']
    with pytest.raises(ValueError,match='UNBOUND_EXTERNAL_PROOF'):
        bind_scope([], [changed], contract=contract,base_plan=plan)


def test_public_full_scope_inventory_is_retained_and_cannot_create_an_empty_loop(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'project'))
    try:
        revision=service.store.source['revision']
        result=service.call('verification.bind_scope',{'create_loop':True})
        assert result['status']=='needs_bindings' and result_exit_code(result)==3
        assert result['validation']['required_count']==1354
        assert len(result['validation']['open_ids'])==1354
        assert len(result['validation']['open_external_prerequisites'])==217
        assert result['loop_created'] is False and result['execution']=='not_run'
        assert service.store.source['revision']==revision
        assert not (service.store.project_dir/'history'/'verification_loops').exists()
        retained=service.call('verification.bind_scope',{'plan_id':result['plan_id']})
        assert retained['plan_id']==result['plan_id']
        plan=json.loads(Path(result['path']).read_text())
        plan['requirements'][0]['text']='weakened'
        Path(result['path']).write_text(json.dumps(plan))
        with pytest.raises(ValueError,match='bytes changed'):
            service.call('verification.bind_scope',{'plan_id':result['plan_id']})
    finally:
        service.manager.close()
