"""Real provider composition and native space witnesses, without fixture answers."""
import copy
import json
from pathlib import Path

import pytest

from imaginery.capability_planner import CapabilityPlanner,GoalPlanner,applicability,expand_requirements
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'planning'))
    yield service
    service.manager.close()


def contract(port,lo=-100,hi=100,**kwargs):
    return {'denotation':'signed_length','type':'scalar','units':'m','frame':'world','clock':'static',
            'information':['public'],'state':'immutable','subject':'body-1','port':port,
            'domain':{'min':lo,'max':hi},**kwargs}


def install(studio,operation,input_contract,output_contract,body,expected,cost=1):
    return studio.call('factory.build',{'spec':{'id':operation,'pure':True,'effects':[],
        'semantic_signature':{'inputs':{'x':input_contract},'outputs':{'value':{'contract':output_contract,'path':'output.value'}},
                              'effects':[],'cost':cost}},
        'code':'def run(d):\n    x=d["x"]\n    return {"value":'+body+'}\n',
        'qualification_cases':[{'input':{'x':x},'checks':[{'path':'value','equals':y}]} for x,y in expected]})


def test_trivalent_denotation_information_occurrence_and_automation():
    force=contract('force',denotation='net_force',units='N',automation_level=2)
    torque=contract('force',denotation='torque',units='N',automation_level=2)
    assert applicability(torque,force)['truth']=='FALSE'
    missing=copy.deepcopy(force);missing.pop('information')
    assert applicability(missing,force)['truth']=='UNKNOWN'
    weak=copy.deepcopy(force);weak['automation_level']=0
    assert applicability(weak,force)['truth']=='FALSE'
    other=copy.deepcopy(force);other['subject']='body-2'
    assert applicability(other,force)['truth']=='FALSE'
    zero=contract('zero',0,0)
    assert applicability(zero,contract('zero',-1,1))['truth']=='TRUE'


def test_uniform_cost_shared_fact_executes_once_through_normal_task(studio):
    source=contract('input',-10,10);middle=contract('doubled',-20,20)
    left=contract('left',-19,21);right=contract('right',-21,19)
    install(studio,'compose.shared',source,middle,'x*2',[(2,4),(-3,-6)],2)
    install(studio,'compose.left',middle,left,'x+1',[(2,3),(-3,-2)],1)
    install(studio,'compose.right',middle,right,'x-1',[(2,1),(-3,-4)],1)
    install(studio,'compose.expensive_left',source,left,'x*2+1',[(2,5),(-3,-5)],2.5)
    install(studio,'compose.expensive_right',source,right,'x*2-1',[(2,3),(-3,-7)],2.5)
    request={'goals':[left,right],'facts':[{'id':'observed_length','contract':source,'value':4.25}],
             'allowed_effects':[],'limits':{'max_expansions':1000}}
    planner=CapabilityPlanner(studio.store);plan=planner.plan(request)
    assert plan['status']=='planned' and plan['cost']==4,plan
    assert len(plan['steps'])==3
    assert [s['operation'] for s in plan['steps']].count('compose.shared')==1
    assert planner.revalidate(plan)['valid_for_dispatch']
    task=studio.call('task.create',{'intent':'Compute both signed offsets from the same measured length','steps':plan['steps']})
    actual=studio.call('task.run',{'task_id':task['id']})
    assert actual['status']=='completed',actual
    outputs={step['operation']:actual['results'][step['id']]['output']['value'] for step in plan['steps']}
    assert outputs=={'compose.shared':8.5,'compose.left':9.5,'compose.right':7.5}
    assert all(actual['results'][step['id']]['receipt']['process_exit_code']==0 for step in plan['steps'])


def test_required_input_becomes_subgoal_and_missing_method_stays_required(studio):
    source=contract('input',-10,10);missing=contract('required_output',-20,20)
    install(studio,'compose.requires_input',source,missing,'x*2',[(2,4),(-3,-6)])
    plan=CapabilityPlanner(studio.store).plan({'goals':[missing],'facts':[]})
    assert plan['status']=='unsolved' and missing in plan['remaining']
    assert source in plan['required_inputs_and_goals']
    assert not plan['steps']
    assert any(q['empty'] and q['definition']==source for q in plan['query_witnesses'])


def test_negative_query_insertion_invalidates_selection_but_unrelated_insert_does_not(studio):
    source=contract('input',-10,10);goal=contract('missing',-20,20)
    request={'goals':[goal],'facts':[{'id':'raw','contract':source,'value':1.3}]}
    planner=CapabilityPlanner(studio.store);absent=planner.plan(request)
    assert absent['status']=='unsolved'
    install(studio,'unrelated.identity',source,contract('unrelated',-10,10),'x',[(1,1),(2,2)])
    assert planner.revalidate(absent)['valid_for_dispatch']
    install(studio,'available.double',source,goal,'x*2',[(1,2),(2,4)])
    stale=planner.revalidate(absent)
    assert stale['functional_valid'] and not stale['selection_current'] and not stale['valid_for_dispatch']
    assert any(row['before']['empty'] and not row['current']['empty'] for row in stale['query_changes'])
    assert planner.plan(request)['status']=='planned'


def test_body_and_fact_changes_cannot_reuse_a_plan(studio):
    source=contract('input',-10,10);goal=contract('output',-20,20)
    built=install(studio,'transform.doubled',source,goal,'x*2',[(1,2),(2,4)])
    planner=CapabilityPlanner(studio.store)
    request={'goals':[goal],'facts':[{'id':'raw','contract':source,'value':3.1}]}
    plan=planner.plan(request);changed=copy.deepcopy(request['facts']);changed[0]['value']=4.2
    assert planner.revalidate(plan,changed)['facts_changed']
    body=studio.store.resolve(built['provider']['path']);body.write_text(body.read_text()+'\n')
    assert planner.revalidate(plan)['body_changes']==['transform.doubled']
    assert planner.plan(request)['status']=='unsolved'
    altered=copy.deepcopy(plan);altered['steps'][0]['args']['x']=999
    with pytest.raises(ValueError,match='retained planning record'):planner.revalidate(altered)


def test_checked_cost_effects_budget_and_unused_cycle(studio):
    source=contract('input',-10,10);goal=contract('output',-20,20)
    install(studio,'valid.double',source,goal,'x*2',[(1,2),(2,4)],2)
    install(studio,'unused.identity_cycle',source,source,'x',[(1,1),(2,2)],0)
    install(studio,'invalid.boolean_cost',source,goal,'x*2',[(1,2),(2,4)],True)
    planner=CapabilityPlanner(studio.store);request={'goals':[goal],'facts':[{'id':'raw','contract':source,'value':2.3}]}
    plan=planner.plan(request)
    assert plan['status']=='planned' and len(plan['steps'])==1
    assert any(x['provider']=='invalid.boolean_cost' for x in plan['rejected'])
    blocked=planner.plan({**request,'limits':{'max_cost':1}})
    assert blocked['status']=='unsolved' and blocked['remaining']==[goal]
    capped=planner.plan({**request,'limits':{'max_expansions':1}})
    assert capped['status']=='unsolved' and capped['reason']=='search_budget_exhausted' and capped['not_a_general_unsat_proof']
    from imaginery.capability_transactions import CapabilityCoordinator
    coordinator=CapabilityCoordinator(studio.store);provider=coordinator.records()['providers']['valid.double']
    provider['semantic_signature']['effects']=['world.write'];provider['effects']=['world.write']
    coordinator.promote(provider,expected_hash=provider['implementation_hash'])
    denied=planner.plan(request)
    assert denied['status']=='unsolved'
    assert any('effects outside' in str(row['reasons']) for row in denied['rejected'])


def test_horn_join_and_complete_empty_inventory_witness():
    facts=[{'predicate':'requested_room','room':'a'},{'predicate':'requested_room','room':'b'},
           {'predicate':'required_kind','room':'a','kind':'office'},
           {'predicate':'required_kind','room':'b','kind':'bedroom'},
           {'predicate':'existing_door','room':'a'}]
    rules=[{'id':'door_requirement','version':'1',
            'when':[{'predicate':'requested_room','room':'?r'},{'predicate':'required_kind','room':'?r','kind':'?k'}],
            'unless':[{'predicate':'existing_door','room':'?r'}],
            'then':[{'predicate':'required_door','room':'?r','room_kind':'?k'}]}]
    expanded=expand_requirements(facts,rules)
    assert {'predicate':'required_door','room':'b','room_kind':'bedroom'} in expanded['facts']
    assert not any(f['predicate']=='required_door' and f['room']=='a' for f in expanded['facts'])
    assert any(q['empty'] and q['complete'] and q['definition']['room']=='b' for q in expanded['queries'])
    unknown=expand_requirements(facts,rules,inventory_complete=False)
    assert unknown['status']=='unknown' and not any(f['predicate']=='required_door' for f in unknown['facts'])


def test_room_goal_keeps_three_obligations_and_executes_actual_native_planner(studio):
    planner=GoalPlanner(studio.store)
    request={'owner_text':'Create three connected rooms with usable doors.',
             'goal':{'domain':'space','room_count':3,'layout_id':'rooms',
                     'programme':[{'id':'office','size':[3,4]},{'id':'bedroom','size':[3,4]}]}}
    discovery=planner.discover(request)
    assert discovery['status']=='discovered' and len(discovery['priors'])==1
    assert len([r for r in discovery['requirements'] if r['predicate']=='required_room'])==3
    before=planner.assess(discovery)
    assert before['status']=='incomplete' and before['remaining']
    task=studio.call('task.create',{'intent':request['owner_text'],'steps':discovery['steps']})
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='completed',done
    measured=planner.assess(discovery)
    assert measured['status']=='passed',measured
    assert measured['connectivity']['rooms']['reachable_room_count']==3
    snapshot=studio.store.snapshot();snapshot['spaces']['rooms']['rooms'].pop()
    studio.store.execute('source.replace',{'source':snapshot})
    changed=planner.assess(discovery)
    assert changed['status']=='incomplete'
    assert any(c['predicate']=='required_room_count' and not c['passed'] for c in changed['checks'])
    truncated=copy.deepcopy(discovery);truncated['requirements']=[r for r in truncated['requirements'] if r['predicate']!='required_room_count']
    with pytest.raises(ValueError,match='independently expanded'):planner.assess(truncated)


def test_unknown_semantic_class_and_missing_observations_remain_open(studio):
    planner=GoalPlanner(studio.store)
    unknown=planner.discover({'owner_text':'Build an inhabited planetary civilization.',
                             'goal':{'domain':'civilization'}})
    assert unknown['status']=='requires_inquiry' and unknown['unresolved'] and not unknown['steps']
    observed=planner.discover({'owner_text':'Reconstruct three rooms from the observed plan.',
        'goal':{'domain':'space','room_count':3,'mode':'ObservationalReconstruction'}})
    assert observed['status']=='requires_inquiry' and not observed['priors'] and not observed['steps']
    assert planner.assess(observed)['status']=='incomplete'
