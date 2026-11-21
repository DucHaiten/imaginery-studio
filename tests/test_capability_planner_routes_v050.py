"""Public plan ownership, current dispatch and independently rebuilt goal coverage."""
import copy

import pytest

from test_capability_planner_v050 import contract,install,studio


def test_owned_semantic_plan_executes_and_survives_its_normal_reuse_promotions(studio):
    source=contract('raw',-10,10);middle=contract('scaled',-20,20);goal=contract('answer',-19,21)
    install(studio,'owned.scale',source,middle,'2*x',[(1,2),(-2,-4)])
    install(studio,'owned.offset',middle,goal,'x+1',[(1,2),(-2,-1)])
    for value in [4.6,-7.3]:
        plan=studio.call('capability.plan',{'goals':[goal],'facts':[{'id':'observation','contract':source,'value':value}]})
        task=studio.call('task.create',{'intent':'Use the measured signed length in its declared frame','semantic_plan':plan})
        actual=studio.call('task.run',{'task_id':task['id']})
        assert actual['status']=='completed',actual
        final=actual['results'][plan['steps'][-1]['id']]['output']['value']
        assert final==pytest.approx(2*value+1)
        assert actual['semantic_revalidation']['valid_for_dispatch']


def test_new_matching_provider_stops_owned_plan_before_any_dispatch(studio):
    source=contract('raw',-10,10);goal=contract('answer',-20,20)
    install(studio,'old.scale',source,goal,'2*x',[(1,2),(-2,-4)],2)
    plan=studio.call('capability.plan',{'goals':[goal],'facts':[{'id':'observation','contract':source,'value':3.7}]})
    task=studio.call('task.create',{'intent':'Compute the selected typed result','semantic_plan':plan})
    install(studio,'new.scale',source,goal,'x+x',[(1,2),(-2,-4)],1)
    actual=studio.call('task.run',{'task_id':task['id']})
    assert actual['status']=='requires_replanning'
    assert not actual['results'] and all(not item['attempts'] for item in actual['items'].values())
    assert actual['semantic_revalidation']['query_changes']


def test_task_refuses_changed_or_omitted_planner_steps(studio):
    source=contract('raw',-10,10);goal=contract('answer',-20,20)
    install(studio,'checked.scale',source,goal,'2*x',[(1,2),(-2,-4)])
    plan=studio.call('capability.plan',{'goals':[goal],'facts':[{'id':'observation','contract':source,'value':2.1}]})
    altered=copy.deepcopy(plan);altered['steps'][0]['args']['x']=9
    with pytest.raises(ValueError,match='retained planning record'):
        studio.call('task.create',{'intent':'Preserve the actual input','semantic_plan':altered})
    changed=copy.deepcopy(plan['steps']);changed[0]['operation']='scene.read'
    with pytest.raises(ValueError,match='steps differ'):
        studio.call('task.create',{'intent':'Preserve the actual input','semantic_plan':plan,'steps':changed})


def test_discovered_room_goal_is_checked_against_current_native_connectivity(studio):
    owner='Create three connected editable rooms with floors and walls.'
    discovery=studio.call('task.discover',{'owner_text':owner,'goal':{'domain':'space','room_count':3,
        'programme':[{'id':'room_a','area_m2':12},{'id':'room_b','area_m2':10}],'bounds':[0,0,12,8],'layout_id':'owned_rooms'}})
    task=studio.call('task.create',{'intent':owner,'discovery':discovery})
    actual=studio.call('task.run',{'task_id':task['id']})
    assert actual['status']=='completed',actual
    assert actual['goal_assessment']['passed']
    assert actual['goal_assessment']['required_count']==13
    source=studio.store.snapshot();source['spaces']['owned_rooms']['rooms'].pop()
    studio.store.execute('source.replace',{'source':source,'script':'independent-removal'},source['revision'])
    reassessed=studio.call('task.assess_goal',{'discovery':discovery})
    assert not reassessed['passed'] and reassessed['remaining']
