"""Accepted narrative storage, authority and deterministic replay witnesses."""
import copy
import pytest
from imaginery.narrative import REDUCER_VERSION, apply_event,create_branch,replay,validate_narrative
from imaginery.store import ProjectStore,digest


def event(eid='opening',version=0,**extra):
    return {'event_id':eid,'expected_version':version,'kind':'authored_canon','delta':{'gate':{'state':'closed'}},**extra}


def test_project_commit_is_idempotent_without_revision_or_history_churn(tmp_path):
    store=ProjectStore.create(tmp_path)
    store.execute('ncl.commit',event())
    revision=store.source['revision'];history=copy.deepcopy(store.history);state=store.snapshot()
    repeated=store.execute('ncl.commit',event())
    assert repeated['result']['idempotent'] and store.source==state and store.history==history
    assert store.source['revision']==revision
    with pytest.raises(ValueError,match='reused'):store.execute('ncl.commit',event(delta={'gate':{'state':'open'}}))
    assert store.source==state and store.history==history
    restored=ProjectStore.open(tmp_path)
    actual=restored.execute('ncl.replay')['result']
    assert actual['canon']['gate']['state']=='closed' and actual['model_calls']==0


def test_subjective_delta_cannot_mutate_canon_or_engine_entities(tmp_path):
    store=ProjectStore.create(tmp_path)
    store.execute('entity.add',{'id':'gate','kind':'box'})
    store.execute('ncl.commit',event())
    geometry=copy.deepcopy(store.source['entities'])
    store.execute('ncl.commit',{'event_id':'belief','expected_version':1,'kind':'subjective','actor_id':'visitor','stimulus_refs':['saw_gate'], 'delta':{'gate':{'state':'open'}}})
    result=store.execute('ncl.replay')['result']
    assert result['canon']['gate']['state']=='closed'
    assert result['subjective']['visitor']['gate']['state']=='open'
    assert store.source['entities']==geometry and result['model_calls']==0
    with pytest.raises(ValueError,match='Physical world outcomes'):
        store.execute('ncl.commit',event('physics',2,kind='physical_outcome'))


def test_frozen_branch_ancestry_isolated_from_later_parent_events():
    data=apply_event({},event(),project_id='project-a')
    fork=create_branch(data,{'name':'alternate','expected_version':1},project_id='project-a')
    assert replay(fork)['canon']==replay(data)['canon']
    fork=apply_event(fork,event('parent-open',1,branch='main',delta={'gate':{'state':'open'}}),'project-a')
    fork=apply_event(fork,event('branch-color',0,branch='alternate',delta={'gate':{'color':'blue'}}),'project-a')
    assert replay(fork,'main')['canon']['gate']=={'state':'open'}
    assert replay(fork,'alternate')['canon']['gate']=={'state':'closed','color':'blue'}
    again=replay(copy.deepcopy(fork),'alternate')
    assert again==replay(fork,'alternate') and again['model_calls']==0
    assert validate_narrative(fork)['accepted_events']==3


@pytest.mark.parametrize('mutation',[
    lambda data:data.update(project_id='another-project'),
    lambda data:data.update(reducer_version='unavailable/9'),
    lambda data:data['branches']['main'].update(version=2),
    lambda data:data['branches']['main']['events'][0]['payload']['delta']['gate'].update(state='forged'),
    lambda data:data['branches']['main']['events'][0].update(previous_hash='forged'),
])
def test_replay_validates_project_version_and_hashchain_before_reducing(mutation):
    data=apply_event({},event(),'project-a');mutation(data)
    with pytest.raises(ValueError):replay(data,project_id='project-a')


def test_foreign_project_stale_version_and_invalid_subjective_refs_are_rejected():
    data=apply_event({},event(),'project-a')
    with pytest.raises(ValueError,match='project'):apply_event(data,event('next',1),'project-b')
    with pytest.raises(ValueError,match='project'):apply_event(data,event('next',1,project_id='project-b'),'project-a')
    with pytest.raises(ValueError,match='version'):apply_event(data,event('next',0),'project-a')
    with pytest.raises(ValueError,match='version'):apply_event(data,event('next',True),'project-a')
    with pytest.raises(ValueError,match='Stimulus'):apply_event(data,event('next',1,kind='subjective',actor_id='a',stimulus_refs=['valid',5]),'project-a')
    with pytest.raises(ValueError,match='reducer'):apply_event(data,event('next',1,reducer_version='wrong/2'),'project-a')


def test_frozen_parent_hash_and_lineage_duplicate_are_rejected():
    data=apply_event({},event(),'project-a');data=create_branch(data,{'name':'fork','expected_version':1},'project-a')
    altered=copy.deepcopy(data);altered['branches']['fork']['parent_digest']='tampered'
    with pytest.raises(ValueError,match='ancestry'):replay(altered)
    inherited=data['branches']['main']['events'][0]['payload']
    previous=data['branches']['fork']['parent_digest']
    duplicate={'payload':inherited,'previous_hash':previous,'event_hash':digest({'previous':previous,'payload':inherited})}
    data['branches']['fork'].update(version=1,events=[duplicate])
    with pytest.raises(ValueError,match='Duplicate event identity'):replay(data)
