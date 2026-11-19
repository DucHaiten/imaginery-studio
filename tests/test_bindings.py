from imaginery.store import ProjectStore
from imaginery.snapshot import prepare_snapshot
from imaginery.physics import CollisionWorld

def test_door_frame_tracks_opening_and_both_colliders_follow_undo(tmp_path):
    s=ProjectStore.create(tmp_path/'scene')
    s.execute('entity.add',{'entity':{'id':'wall','kind':'wall','params':{'width':4,'height':3,'thickness':.2,'openings':[{'id':'entry','kind':'door','width':1,'height':2.1,'x':0,'z':0}]}}})
    s.execute('entity.add',{'entity':{'id':'frame','kind':'frame','params':{'opening_binding':{'wall_id':'wall','opening_id':'entry','role':'frame','border':.07,'depth':.12}}}})
    assert s.entity('frame')['parent']=='wall'
    assert abs(s.entity('frame')['params']['width']-1.14)<.0001
    assert s.entity('frame')['params']['open_bottom']
    first=prepare_snapshot(s.snapshot(),s.project_dir)
    assert CollisionWorld(first,s.project_dir).sweep_capsule([.35,-.6,.02],[.35,.6,.02])['blocked']
    s.execute('entity.update',{'id':'wall','patch':{'params':{'openings':[{'id':'entry','kind':'door','width':1.2,'height':2.1,'x':0,'z':0}]}}})
    assert abs(s.entity('frame')['params']['width']-1.34)<.0001
    second=prepare_snapshot(s.snapshot(),s.project_dir)
    assert not CollisionWorld(second,s.project_dir).sweep_capsule([.35,-.6,.02],[.35,.6,.02])['blocked']
    s.execute('undo');assert s.entity('wall')['params']['openings'][0]['width']==1
    third=prepare_snapshot(s.snapshot(),s.project_dir)
    assert CollisionWorld(third,s.project_dir).sweep_capsule([.35,-.6,.02],[.35,.6,.02])['blocked']
    s.execute('entity.remove',{'id':'wall'});assert not s.source['entities']
    s.execute('undo');assert {e['id'] for e in s.source['entities']}=={'wall','frame'}
