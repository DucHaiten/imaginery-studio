from imaginery.store import empty_project
from imaginery.geometry import compile_entity
from imaginery.physics import CollisionWorld

def test_ink_door_edit_changes_actual_capsule_passage(tmp_path):
    source=empty_project('Door collision')
    entity={'id':'wall','kind':'wall','visible':True,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{'width':4,'height':3,'thickness':.2,'openings':[{'id':'door','kind':'door','width':.7,'height':2.1,'x':0,'z':0}]}}
    entity['geometry']=compile_entity(entity,tmp_path,1);source['entities']=[entity]
    first=CollisionWorld(source,tmp_path).sweep_capsule([.17,-.6,.02],[.17,.6,.02],radius=.22)
    assert first['blocked'] and first['hits'][0]['entity_id']=='wall'
    source['revision']=1;entity['params']['openings'][0]['width']=.9;entity['geometry']=compile_entity(entity,tmp_path,1)
    second=CollisionWorld(source,tmp_path).sweep_capsule([.17,-.6,.02],[.17,.6,.02],radius=.22)
    assert not second['blocked'] and second['revision']==1
    side=CollisionWorld(source,tmp_path).sweep_capsule([1,-.6,.02],[1,.6,.02])
    assert side['blocked']
