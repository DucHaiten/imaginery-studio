import copy
from pathlib import Path
import pytest
from imaginery.service import StudioService
from imaginery.store import ProjectStore,digest
from imaginery.network_game import WorldPeer

@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'game'));worlds=[]
    yield s,worlds
    s.session.close()
    for wid in worlds:
        try:s.call('world.close',{'world_id':wid})
        except Exception:pass
    s.manager.close()

def test_actual_game_inventory_door_save_and_rollback(studio,tmp_path):
    s,worlds=studio
    result=s.call('world.create',{'gravity':[0,0,0],'bodies':[
      {'id':'player','kind':'sphere','radius':.1,'position':[-.5,0,.2]},
      {'id':'key','kind':'box','size':[.03,.03,.03],'position':[-.3,0,.2]},
      {'id':'door','kind':'box','size':[.1,4,1],'position':[0,0,.5]}],
      'game':{'interactions':{'key':{'actions':['pickup','drop'],'reach_m':1},'door':{'actions':['toggle','use'],'reach_m':10,'requires_item':'key','open_position':[0,4,.5],'closed_position':[0,0,.5],'consume_item':'ticket','effects':{'unlocked':True}}}}})
    wid=result['world_id'];worlds.append(wid)
    with pytest.raises(RuntimeError,match='requires'):s.call('world.interact',{'world_id':wid,'entity_id':'player','target_id':'door','action':'toggle'})
    assert s.call('world.state',{'world_id':wid})['state_hash']==result['state_hash']
    s.call('world.interact',{'world_id':wid,'entity_id':'player','target_id':'key','action':'pickup'})
    s.call('world.interact',{'world_id':wid,'entity_id':'player','target_id':'door','action':'toggle'})
    prior=s.call('world.state',{'world_id':wid})
    with pytest.raises(RuntimeError,match='Consumable'):s.call('world.interact',{'world_id':wid,'entity_id':'player','target_id':'door','action':'use'})
    assert s.call('world.state',{'world_id':wid})['state_hash']==prior['state_hash']
    save=s.call('world.save',{'world_id':wid,'path':str(tmp_path/'game.json')})
    moved=s.call('world.navigate',{'world_id':wid,'entity_id':'player','target':[.5,0,.2],'cell_m':.1,'margin_m':.2})
    assert moved['details']['reached']
    loaded=s.call('world.load',{'world_id':wid,'path':save['path']});assert loaded['game']['inventories']['player']==['key'] and loaded['game']['flags']['door_open']

def test_two_real_tcp_peers_converge_and_reject_spoof_sequence(studio):
    s,worlds=studio;world=s.call('world.create',{'gravity':[0,0,0],'bodies':[{'id':'a','kind':'sphere','radius':.1,'position':[0,0,0]},{'id':'b','kind':'sphere','radius':.1,'position':[1,0,0]}]});wid=world['world_id'];worlds.append(wid)
    a=WorldPeer(s.call('world.connect',{'world_id':wid,'entity_id':'a'}));b=WorldPeer(s.call('world.connect',{'world_id':wid,'entity_id':'b'}))
    moved=a.request('navigate',target=[0,1,0],cell_m=.1,margin_m=.2);repeat=a.request('navigate',target=[0,1,0],cell_m=.1,margin_m=.2,sequence=1);assert moved==repeat
    with pytest.raises(RuntimeError,match='Out-of-order'):a.request('state',sequence=3)
    with pytest.raises(RuntimeError,match='another actor'):b.request('action',entity_id='a',action='transform',position=[9,9,9])
    state_a=a.request('state');state_b=b.request('state');assert state_a['state_hash']==state_b['state_hash']
    forged=copy.deepcopy(a.connection);forged['token']='00'*32
    with pytest.raises(RuntimeError,match='authentication'):WorldPeer(forged).request('state',sequence=a.sequence+1)

def test_observer_and_manual_play_never_change_authored_scene(studio):
    s,_=studio;s.call('camera.set',{'patch':{'position':[-1,0,1.7],'target':[1,0,1.7]}})
    s.call('entity.add',{'entity':{'id':'wall','kind':'box','position':[0,0,1],'params':{'size':[.1,4,2]}}})
    before=digest(s.store.snapshot());s.call('session.mode',{'mode':'observer'});s.call('session.input',{'kind':'move','y':1,'distance_m':2})
    assert s.session.camera['position'][0]==1 and digest(s.store.snapshot())==before
    s.call('session.mode',{'mode':'play'})
    for i in range(8):s.call('session.input',{'kind':'move','y':1,'distance_m':.22})
    assert s.session.camera['position'][0]<-.22 and digest(s.store.snapshot())==before
    observed=s.call('session.snapshot');assert observed['owner']=='play' and observed['source']['camera']!=s.store.source['camera']
    s.call('session.mode',{'mode':'authoring'});assert digest(s.store.snapshot())==before
