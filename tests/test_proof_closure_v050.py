"""Actual dispatcher dataflow and immutable support, independent of work order."""
import copy
import json
from pathlib import Path
import sqlite3

import pytest

from imaginery.capabilities import CapabilityRegistry
from imaginery.capability_transactions import CapabilityCoordinator
from imaginery.proof_closure import ProofClosure
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'resource-pool'))
    service=StudioService(ProjectStore.create(tmp_path/'proof-project'))
    yield service
    service.manager.close()


def build(service,name,expression,expected,**spec):
    return service.call('factory.build',{'spec':{'id':name,'pure':True,'effects':[],**spec},
        'code':'def run(data):\n    return {"value":'+expression+'}\n',
        'qualification_cases':[{'input':{'x':x},'checks':[{'path':'value','equals':value}]} for x,value in expected]})


def graph(service,*,unknown=False):
    for name in ('origin','unrelated'):
        service.call('entity.add',{'entity':{'id':name,'kind':'box','params':{'size':[1,2,3]}}})
    build(service,'numbers.double','data["x"]*2',[(1,2),(-4,-8)],unknown_read_footprint=unknown)
    build(service,'numbers.identity','data["x"]',[(1,1),(-4,-4)])
    build(service,'numbers.shift','data["x"]+1',[(1,2),(-4,-3)])
    return service.call('task.create',{'intent':'Compute the linked numeric outputs and the independent ordered value','steps':[
        {'id':'base','operation':'numbers.double','args':{'x':3},'reads':['entities.origin'],
         'checks':[{'path':'output.value','equals':6}]},
        {'id':'ordered','operation':'numbers.identity','args':{'x':11},'depends_on':['base'],
         'reads':['entities.unrelated'],'checks':[{'path':'output.value','equals':11}]},
        {'id':'child','operation':'numbers.shift','args':{'x':{'$result':'base.output.value'}},'depends_on':['base'],
         'checks':[{'path':'output.value','equals':7}]},
        {'id':'grand','operation':'numbers.double','args':{'x':{'$result':'child.output.value'}},'depends_on':['child'],
         'checks':[{'path':'output.value','equals':14}]}]})


def finish(service,task):
    result=service.call('task.run',{'task_id':task['id'],'workers':2})
    assert result['status']=='completed',result
    assert all(value['proof_occurrence']['status']=='current' for value in result['results'].values()),result
    return result


def ids(task):return {name:value['proof_occurrence']['occurrence_id'] for name,value in task['results'].items()}


def test_actual_revocation_stales_consumed_descendants_but_preserves_order_only_work(studio):
    done=finish(studio,graph(studio));collector=ProofClosure(studio.store);observed=ids(done)
    ordered=collector.occurrence(observed['ordered']);child=collector.occurrence(observed['child'])
    assert ordered['work_predecessors']==['base'] and not ordered['consumed_support']
    assert child['consumed_support'][0]['occurrence_id']==observed['base']
    assert child['consumed_support'][0]['argument_path']==['x']
    assert child['consumed_support'][0]['output_path']==['output','value']
    files={name:dict(collector.occurrence(identity)['actual_files']) for name,identity in observed.items()}
    revoked=studio.call('proof.revoke',{'occurrence_id':observed['base'],'reason':'The source observation is withdrawn by its owner'})
    assert set(revoked['affected_occurrence_ids'])=={observed[name] for name in ('base','child','grand')}
    for name in ('base','child','grand'):assert studio.call('proof.assess',{'occurrence_id':observed[name]})['status']=='stale'
    assert studio.call('proof.assess',{'occurrence_id':observed['ordered']})['status']=='current'
    assert all(file_sha256(path)==sha for observed_files in files.values() for path,sha in observed_files.items())
    current=studio.call('proof.assess',{'task_id':done['id']})
    assert current['status']=='stale' and not current['required_literal_and']
    assert not current['whole_original_criterion_qualified']
    repaired=finish(studio,done)
    assert len(repaired['items']['ordered']['attempts'])==1
    assert repaired['results']['ordered']['proof_occurrence']['occurrence_id']==observed['ordered']
    assert all(len(repaired['items'][name]['attempts'])==2 for name in ('base','child','grand'))
    assert studio.call('proof.assess',{'task_id':done['id']})['status']=='current'


def test_new_equivalent_execution_does_not_replace_actual_old_consumed_support(studio):
    done=finish(studio,graph(studio));old=ids(done);collector=ProofClosure(studio.store)
    studio.call('task.retry',{'task_id':done['id'],'step_id':'base'})
    newer=finish(studio,done);new=ids(newer)
    assert old['base']!=new['base'] and old['child']!=new['child']
    old_child=collector.occurrence(old['child'])
    assert old_child['consumed_support'][0]['occurrence_id']==old['base']
    assert collector.assess({'occurrence_id':old['child']})['status']=='current'
    assert collector.assess({'occurrence_id':old['grand']})['status']=='current'
    assert newer['results']['grand']['output']['value']==done['results']['grand']['output']['value']==14


def test_actual_missing_positive_remains_unknown_and_retrospective_receipt_is_rejected(studio):
    task=graph(studio);partial=studio.call('task.run',{'task_id':task['id'],'max_steps':1})
    collector=ProofClosure(studio.store);assessment=collector.assess({'task_id':task['id']})
    assert partial['status']=='ready' and len(partial['results'])==1
    assert assessment['required_step_count']==4 and assessment['status']=='unknown'
    assert not assessment['required_literal_and'] and sum(row['status']=='unknown' for row in assessment['observations'])==3
    step=next(step for step in partial['steps'] if step['id']=='base')
    provider=CapabilityRegistry(studio.store).resolve({'operation':step['operation']})['provider']
    prepared=collector.prepare(partial,step,step['args'],provider)
    with pytest.raises(ValueError,match='predates its sealed'):
        collector.record(prepared,partial['results']['base'])
    invented=copy.deepcopy(partial['results']['base']);invented['execution_lease_id']='not-an-actual-lease'
    with pytest.raises(ValueError,match='completed actual collected'):
        collector.record(prepared,invented)
    fake=copy.deepcopy(prepared);fake['preparation_hash']='0'*64
    with pytest.raises(ValueError,match='identity changed'):collector.record(fake,partial['results']['base'])


def test_canonical_support_cannot_be_omitted_from_actual_bound_arguments(studio):
    done=finish(studio,graph(studio));collector=ProofClosure(studio.store)
    step=next(step for step in done['steps'] if step['id']=='child')
    provider=CapabilityRegistry(studio.store).resolve({'operation':step['operation']})['provider']
    with pytest.raises(ValueError,match='canonical actual argument'):
        collector.prepare(done,step,{'x':100},provider)
    altered=copy.deepcopy(step);altered['args']={'x':6}
    with pytest.raises(ValueError,match='actual current task contract'):
        collector.prepare(done,altered,{'x':6},provider)
    prepared=collector.prepare(done,step,{'x':6},provider)
    actual=studio.call('factory.invoke',{'provider_id':step['operation'],'input':{'x':6}})
    # A caller's short projection is not the immutable canonical preparation.
    handle=collector.record({**prepared,'required_support':[],'consumed_support':[]},actual)
    retained=collector.occurrence(handle['occurrence_id'])
    assert len(retained['canonical_required_support'])==len(retained['consumed_support'])==1
    assert retained['consumed_support'][0]['occurrence_id']==ids(done)['base']


def test_changed_declared_read_stales_only_its_exact_support_branch(studio):
    done=finish(studio,graph(studio));collector=ProofClosure(studio.store);observed=ids(done)
    studio.call('entity.update',{'id':'unrelated','patch':{'position':[5,0,0]}})
    assert collector.assess({'occurrence_id':observed['ordered']})['status']=='stale'
    for name in ('base','child','grand'):assert collector.assess({'occurrence_id':observed[name]})['status']=='current'
    studio.call('entity.update',{'id':'origin','patch':{'position':[1,0,0]}})
    for name in ('base','child','grand'):assert collector.assess({'occurrence_id':observed[name]})['status']=='stale'


def state_contract(port='state',units='m'):
    return {'denotation':'accumulated_distance','type':'scalar','units':units,'frame':'world','clock':'step',
            'information':['public'],'state':'immutable','subject':'integrator','port':port,
            'domain':{'min':-100,'max':100}}


def test_explicit_typed_prior_state_is_support_without_current_work_order(studio):
    contract=state_contract()
    studio.call('factory.build',{'spec':{'id':'state.advance','pure':True,'effects':[],
        'semantic_signature':{'inputs':{'state':contract,'delta':state_contract('delta')},
            'outputs':{'value':{'contract':contract,'path':'output.value'}},'effects':[],'cost':1}},
        'code':'def run(d):\n    return {"value":d["state"]+d["delta"]}\n',
        'qualification_cases':[{'input':{'state':1,'delta':2},'checks':[{'path':'value','equals':3}]},
                               {'input':{'state':3,'delta':-2},'checks':[{'path':'value','equals':1}]}]})
    intent='Advance the explicitly supplied numeric state'
    first=studio.call('task.create',{'intent':intent,'steps':[{'id':'advance','operation':'state.advance',
        'args':{'state':0,'delta':1.5},'checks':[{'path':'output.value','equals':1.5}]}]})
    old=finish(studio,first);old_id=ids(old)['advance']
    binding={'argument_path':['state'],'occurrence_id':old_id,'output_path':['output','value']}
    second=studio.call('task.create',{'intent':intent,'steps':[{'id':'advance','operation':'state.advance',
        'args':{'state':1.5,'delta':2.25},'proof_prior_state':[binding],
        'checks':[{'path':'output.value','equals':3.75}]}]})
    new=finish(studio,second);collector=ProofClosure(studio.store);new_id=ids(new)['advance']
    record=collector.occurrence(new_id)
    assert not record['work_predecessors'] and record['consumed_support'][0]['kind']=='prior_state'
    assert record['consumed_support'][0]['occurrence_id']==old_id
    assert record['consumed_support'][0]['prior_state_contract']==contract
    revoked=collector.revoke({'occurrence_id':old_id,'reason':'Prior state measurement withdrawn'})
    assert set(revoked['affected_occurrence_ids'])=={old_id,new_id}
    assert collector.assess({'occurrence_id':new_id})['status']=='stale'


def test_wrong_typed_prior_state_blocks_actual_dispatch(studio):
    contract=state_contract()
    studio.call('factory.build',{'spec':{'id':'state.forward','pure':True,'effects':[],
        'semantic_signature':{'inputs':{'state':contract},'outputs':{'value':{'contract':contract,'path':'output.value'}},'effects':[],'cost':1}},
        'code':'def run(d):\n    return {"value":d["state"]}\n',
        'qualification_cases':[{'input':{'state':1},'checks':[{'path':'value','equals':1}]},
                               {'input':{'state':2},'checks':[{'path':'value','equals':2}]}]})
    intent='Retain the explicitly typed state'
    first=studio.call('task.create',{'intent':intent,'steps':[{'id':'first','operation':'state.forward','args':{'state':3},'checks':[{'path':'output.value','equals':3}]}]})
    done=finish(studio,first);prior=ids(done)['first']
    coordinator=CapabilityCoordinator(studio.store);provider=coordinator.records()['providers']['state.forward']
    provider['semantic_signature']['inputs']['state']=state_contract(units='kg')
    coordinator.promote(provider,expected_hash=provider['implementation_hash'])
    second=studio.call('task.create',{'intent':intent,'steps':[{'id':'second','operation':'state.forward','args':{'state':3},
        'proof_prior_state':[{'argument_path':['state'],'occurrence_id':prior,'output_path':['output','value']}],
        'checks':[{'path':'output.value','equals':3}]}]})
    before=coordinator.records()['providers']['state.forward']['uses']
    result=studio.call('task.run',{'task_id':second['id']})
    assert result['status']=='needs_repair'
    assert all(attempt['phase']=='proof_admission' for attempt in result['items']['second']['attempts'])
    assert coordinator.records()['providers']['state.forward']['uses']==before
    assert result['items']['second']['proof_preparation']['dispatch_allowed'] is False
    assert 'second' not in result['results']


def test_reverse_closure_uses_immutable_support_even_if_derived_index_is_missing(studio):
    done=finish(studio,graph(studio));collector=ProofClosure(studio.store);observed=ids(done)
    with sqlite3.connect(collector.path) as db:db.execute('DELETE FROM proof_support')
    actual=collector.revoke({'occurrence_id':observed['base'],'reason':'Withdraw actual source support after derived index loss'})
    assert set(actual['affected_occurrence_ids'])=={observed[name] for name in ('base','child','grand')}
    assert collector.assess({'occurrence_id':observed['grand']})['status']=='stale'
    assert collector.assess({'occurrence_id':observed['ordered']})['status']=='current'


def test_unknown_read_footprint_expands_to_current_source_without_a_fake_precise_claim(studio):
    done=finish(studio,graph(studio,unknown=True));collector=ProofClosure(studio.store);observed=ids(done)
    record=collector.occurrence(observed['base'])
    assert record['basis']['unknown_read_footprint'] and set(record['basis']['reads'])=={'$source'}
    studio.call('entity.update',{'id':'unrelated','patch':{'position':[6,0,0]}})
    assert collector.assess({'occurrence_id':observed['base']})['status']=='stale'
    assert collector.assess({'occurrence_id':observed['grand']})['status']=='stale'
