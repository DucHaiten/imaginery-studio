"""Automatic finite need compilation, fresh validation and normal task consumers."""
import copy
from decimal import Decimal
from pathlib import Path

import pytest

from imaginery.capability_planner import compile_synthesis_need
from test_capability_planner_v050 import contract,studio


def need_request():
    def observed(current,target):
        return {'input':{'current':current,'target':target},
                'expected':float(Decimal(str(target))/Decimal(str(current)))}
    measured=contract('current_height',.1,30,frame='none')
    target=contract('target_height',.1,30,frame='none')
    goal=contract('dimension_ratio',0,301,frame='none',units='unitless',denotation='dimension_ratio')
    return {'goals':[goal],'facts':[{'id':'current','contract':measured,'value':8.3},
                                    {'id':'desired','contract':target,'value':.27}],
            'synthesis_needs':[{'operation':'dimensions.required_ratio','goal_index':0,
                'input_facts':{'current':'current','target':'desired'},
                'public_examples':[observed(2,5),observed(3,1)],
                'validation_cases':[observed(7.2,.4),observed(.9,12.3)],
                'grammar':{'operations':['add','sub','mul','div'],'constants':[]},
                'limits':{'max_nodes':3,'max_candidates':1000}}]}


def test_normal_missing_need_builds_its_own_toolspec_then_executes_real_body(studio):
    request=need_request()
    assert 'spec' not in request['synthesis_needs'][0]
    assert studio.call('capability.resolve',{'operation':'dimensions.required_ratio'})['provider'] is None
    plan=studio.call('capability.plan',request)
    assert plan['status']=='planned',plan
    attempt=plan['synthesis_attempts'][0]
    assert attempt['status']=='qualified' and not attempt['search_used_withheld_values']
    spec=attempt['compiler']['request']['spec']
    assert spec['inputs']['current']['dimensions']=={'length':1} and spec['output']['dimensions']=={}
    assert spec['inputs']['current']['domain']=={'min':.1,'max':30}
    observed=attempt['observed'];candidate=Path(observed['candidate']['candidate_path']).read_text()
    assert 'validation_cases' not in candidate
    assert observed['qualification']['sealed_ns']<observed['qualification']['validated_ns']
    for values in ((8.3,.27),(7.7,14.4)):
        current=copy.deepcopy(request)
        current['facts'][0]['value'],current['facts'][1]['value']=values
        resolved=studio.call('capability.plan',current)
        assert resolved['status']=='planned' and 'synthesis_attempts' not in resolved
        task=studio.call('task.create',{'intent':'Fulfil the exact dimensional conversion need','semantic_plan':resolved})
        done=studio.call('task.run',{'task_id':task['id']})
        assert done['status']=='completed',done
        result=done['results'][resolved['steps'][-1]['id']]
        assert result['output']['value']==pytest.approx(float(Decimal(str(values[1]))/Decimal(str(values[0]))))
        assert result['receipt']['process_exit_code']==0 and result['receipt']['reuse_kind']=='independent_normal_route'
    assert result['provider_state']=='QUALIFIED_NORMAL_REUSE'


@pytest.mark.parametrize('change,reason',[
    ('domain','bounded public domain'),('units','Unit scale/conversion'),('information','public information'),('state','Stateful synthesis')])
def test_missing_or_unadmitted_input_semantics_remain_exact_prerequisites(studio,change,reason):
    request=need_request();fact=request['facts'][0]['contract']
    if change=='domain':fact.pop('domain')
    elif change=='units':fact['units']='cm'
    elif change=='information':fact['information']=['private']
    else:fact['state']='changing'
    result=studio.call('capability.plan',request)
    assert result['status']=='unsolved' and result['remaining']==request['goals']
    assert result['synthesis_attempts'][0]['status']=='requires_inquiry'
    assert reason in result['synthesis_attempts'][0]['reason']
    assert studio.call('capability.resolve',{'operation':'dimensions.required_ratio'})['provider'] is None


def test_failed_independent_need_does_not_research_same_exposed_split(studio):
    left=contract('left',-10,10,frame='none',units='unitless')
    right=contract('right',-10,10,frame='none',units='unitless')
    goal=contract('difference',-20,20,frame='none',units='unitless')
    request={'goals':[goal],'facts':[{'id':'a','contract':left,'value':4},{'id':'b','contract':right,'value':1}],
        'synthesis_needs':[{'operation':'numbers.difference','input_facts':{'x':'a','y':'b'},
            'public_examples':[{'input':{'x':1,'y':1},'expected':0},{'input':{'x':2,'y':2},'expected':0}],
            'validation_cases':[{'input':{'x':3,'y':7},'expected':4},{'input':{'x':-2,'y':5},'expected':7}],
            'grammar':{'operations':['sub'],'constants':[]},'limits':{'max_nodes':3}}]}
    failed=studio.call('capability.plan',request)
    assert failed['status']=='unsolved' and failed['synthesis_attempts'][0]['status']=='requires_implementation'
    first=failed['synthesis_attempts'][0]['observed']['candidate']['candidate_id']
    request['facts'][0]['value']=6
    repeated=studio.call('capability.plan',request)
    assert repeated['synthesis_attempts'][0]['observed']['candidate']['candidate_id']==first
    assert len(list((studio.store.project_dir/'recipes'/'synthesis').glob('*/candidate.json')))==1
    assert not repeated['steps'] and repeated['remaining']==request['goals']


def test_output_domain_is_a_real_synthesis_requirement(studio):
    request=need_request();request['goals'][0]['domain']={'min':0,'max':1}
    compiled=compile_synthesis_need(request['goals'],request['facts'],request['synthesis_needs'][0])
    assert compiled['request']['spec']['output']['domain']=={'min':0,'max':1}
    result=studio.call('capability.plan',request)
    assert result['status']=='unsolved'
    attempt=result['synthesis_attempts'][0]
    assert attempt['status']=='requires_implementation'
    assert attempt['observed']['candidate']['not_a_general_unsat_proof']
