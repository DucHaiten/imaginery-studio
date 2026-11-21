import json
from pathlib import Path
import pytest
from imaginery.store import ProjectStore,digest
from imaginery.service import StudioService

@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'world-project'));worlds=[]
    yield s,worlds
    for wid in worlds:
        try:s.call('world.close',{'world_id':wid})
        except Exception:pass
    s.manager.close()

def test_native_fast_collision_replay_outbox_and_authoring_isolation(studio,tmp_path):
    s,worlds=studio;before=digest(s.store.snapshot())
    state=s.call('world.create',{'gravity':[0,0,0],'bodies':[
        {'id':'wall','kind':'box','size':[.02,2,2],'position':[0,0,0]},
        {'id':'ball','kind':'sphere','radius':.05,'mass_kg':1,'position':[-1,0,0],'velocity':[30,0,0]}]})
    wid=state['world_id'];worlds.append(wid)
    outcome=s.call('world.step',{'world_id':wid,'seconds':.1,'event_id':'thin-wall-hit'})
    assert outcome['state']['bodies']['ball']['position'][0]<0
    assert outcome['details']['contacts'] and outcome['details']['substeps']>=600
    again=s.call('world.step',{'world_id':wid,'seconds':.1,'event_id':'thin-wall-hit'})
    assert outcome==again
    assert digest(s.store.snapshot())==before
    saved=s.call('world.save',{'world_id':wid,'path':str(tmp_path/'save.json')})
    s.call('world.step',{'world_id':wid,'seconds':.2,'event_id':'later'})
    restored=s.call('world.load',{'world_id':wid,'path':saved['path']})
    assert restored['state_hash']==saved['state_hash']
    one=s.call('ncl.project_outcome',{'world_id':wid,'event_id':'thin-wall-hit'})
    revision=s.store.source['revision']
    two=s.call('ncl.project_outcome',{'world_id':wid,'event_id':'thin-wall-hit'})
    assert one['delivery']==two['delivery']=='delivered' and s.store.source['revision']==revision
    with pytest.raises(RuntimeError,match='different action'):
        s.call('world.step',{'world_id':wid,'seconds':.2,'event_id':'thin-wall-hit'})

def test_world_restarts_owner_and_uses_current_obstacles(studio):
    s,worlds=studio
    state=s.call('world.create',{'gravity':[0,0,0],'bodies':[
      {'id':'actor','kind':'sphere','radius':.15,'position':[-1,0,.3]},
      {'id':'door','kind':'box','size':[.15,5,1],'position':[0,0,.5]}]})
    wid=state['world_id'];worlds.append(wid)
    blocked=s.call('world.navigate',{'world_id':wid,'entity_id':'actor','target':[1,0,.3],'margin_m':.5,'cell_m':.1})
    assert blocked['details']['reached'] is False
    s.call('world.action',{'world_id':wid,'entity_id':'door','action':'transform','position':[0,4,.5],'event_id':'open'})
    reached=s.call('world.navigate',{'world_id':wid,'entity_id':'actor','target':[1,0,.3],'margin_m':.5,'cell_m':.1})
    assert reached['details']['reached'] is True
    last=s.call('world.state',{'world_id':wid})
    s.call('world.close',{'world_id':wid})
    recovered=s.call('world.state',{'world_id':wid})
    assert recovered['state_hash']==last['state_hash']

def test_world_mesh_and_parent_transforms(studio):
    s,worlds=studio
    s.call('entity.add',{'entity':{'id':'parent','kind':'box','position':[2,0,0],'params':{'size':[1,1,1]}}})
    s.call('mesh.create',{'id':'tetra','vertices':[[0,0,0],[1,0,0],[0,1,0],[0,0,1]],'faces':[[0,2,1],[0,1,3],[0,3,2],[1,2,3]]})
    s.call('entity.update',{'id':'tetra','patch':{'parent':'parent','position':[0,0,2]}})
    state=s.call('world.create',{'gravity':[0,0,0]});worlds.append(state['world_id'])
    assert state['bodies']['tetra']['position']==[2,0,2]

def test_outcome_identity_is_scoped_by_world_and_delivery_survives_undo(studio):
    s,worlds=studio
    for index in range(2):
        state=s.call('world.create',{'gravity':[0,0,0],'bodies':[]})
        wid=state['world_id'];worlds.append(wid)
        s.call('world.step',{'world_id':wid,'seconds':.01*(index+1),'event_id':'tick'})
        assert s.call('ncl.project_outcome',{'world_id':wid,'event_id':'tick'})['delivery']=='delivered'
    canon=s.call('ncl.replay')['result']['canon']['world_observations']
    assert canon[worlds[0]]['tick']['world_id']==worlds[0]
    assert canon[worlds[1]]['tick']['world_id']==worlds[1]
    s.call('undo')
    assert worlds[1] not in s.call('ncl.replay')['result']['canon']['world_observations']
    redelivered=s.call('ncl.project_outcome',{'world_id':worlds[1],'event_id':'tick'})
    assert redelivered['delivery']=='delivered'
    assert s.call('ncl.replay')['result']['canon']['world_observations'][worlds[1]]['tick']['time_seconds']==.02

def test_outcome_retry_keeps_bound_narrative_branch(studio,monkeypatch):
    s,worlds=studio
    state=s.call('world.create',{'gravity':[0,0,0],'bodies':[]});wid=state['world_id'];worlds.append(wid)
    s.call('world.step',{'world_id':wid,'seconds':.01,'event_id':'accepted'})
    original=s.store.execute
    def interrupted(name,*args,**kwargs):
        if name=='ncl.commit':raise RuntimeError('simulated interrupted inbox')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(s.store,'execute',interrupted)
    with pytest.raises(RuntimeError,match='interrupted inbox'):
        s.call('ncl.project_outcome',{'world_id':wid,'event_id':'accepted'})
    monkeypatch.setattr(s.store,'execute',original)
    s.call('ncl.branch',{'name':'alternative','expected_version':0})
    s.call('ncl.project_outcome',{'world_id':wid,'event_id':'accepted'})
    main=s.call('ncl.replay',{'branch':'main'})['result']
    other=s.call('ncl.replay',{'branch':'alternative'})['result']
    assert main['canon']['world_observations'][wid]['accepted']['world_id']==wid
    assert 'world_observations' not in other['canon']
