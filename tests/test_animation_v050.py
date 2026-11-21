"""Compare exported animation against actual source-time geometry."""
import numpy as np

from imaginery.assets import (Z_TO_Y,Y_TO_Z,_animated_nodes,_entity_matrix,_read_gltf,
                              _read_ply,_world_matrices,export_glb,import_model,evaluate_imported_clip)
from imaginery.store import ProjectStore,evaluate_timeline
from imaginery.snapshot import prepare_snapshot
from imaginery.service import StudioService
from test_assets import fixture
from test_assets_upgrade import scene


def test_multi_axis_euler_motion_preserves_full_turn_and_intermediate_orientation(tmp_path):
    source=scene(kind='box')
    source['timeline']['duration']=1
    source['timeline']['tracks']=[{'target':'surface','property':'rotation','interpolation':'linear',
                                 'keyframes':[{'time':0,'value':[30,50,20]},{'time':1,'value':[390,170,290]}]}]
    path=tmp_path/'rotation.glb'
    export_glb(source,tmp_path,path,export_mode='animated',source_snapshot=source)
    doc,buffers,_=_read_gltf(path)
    for time in np.linspace(0,1,37):
        nodes,_,_=_animated_nodes(doc,buffers,float(time),0,False)
        actual=_world_matrices(doc,nodes)[0]
        expected=Z_TO_Y@_entity_matrix(evaluate_timeline(source,float(time))['entities'][0])@Y_TO_Z
        assert np.allclose(actual,expected,atol=.00002),time


def test_selected_retimed_loop_skin_and_native_motion_compose_in_one_clip(tmp_path):
    original=tmp_path/'animated.glb';fixture(original,animated=True)
    project=tmp_path/'project';store=ProjectStore.create(project);service=StudioService(store)
    try:
        service.call('model.import',{'path':str(original),'asset_id':'actor'})
        entity_id=store.source['entities'][0]['id'];binding=store.source['timeline']['clips'][0]
        store.execute('timeline.clip',{'id':binding['id'],'patch':{'start':.35,'speed':1.7,'loop':True}})
        store.execute('timeline.set',{'patch':{'duration':2}})
        for time,position,rotation in [(0,[.3,.1,.2],[10,20,30]),(2,[1.7,.8,.5],[110,-30,120])]:
            store.execute('timeline.key',{'target':entity_id,'property':'position','time':time,'value':position})
            store.execute('timeline.key',{'target':entity_id,'property':'rotation','time':time,'value':rotation})
        source=store.snapshot();compiled=prepare_snapshot(source,project,time=0)
        exported=tmp_path/'composed.glb'
        result=export_glb(compiled,project,exported,source_snapshot=source,export_mode='animated')
        assert result['animations']==1 and result['skins']==1
        assert result['composed_animation'][0]['channels']==2
        reopened=import_model(exported,tmp_path/'consumer',asset_id='consumer')
        for t in [0,.2,.35,.56,.931,1.2,1.7,2.0]:
            source_frame=prepare_snapshot(source,project,time=t)
            entity=source_frame['entities'][0]
            vertices=_read_ply(project/entity['geometry']['path'])[0]
            matrix=_entity_matrix(entity)
            expected=vertices@matrix[:3,:3].T+matrix[:3,3]
            consumer=evaluate_imported_clip(reopened,tmp_path/'consumer',t,clip=0,loop=False)
            actual=_read_ply(tmp_path/'consumer'/consumer['entities'][0]['geometry']['path'])[0]
            assert np.allclose(actual,expected,atol=.00004),(t,actual,expected)
    finally:service.manager.close()


def test_native_actor_rig_pose_clips_and_wrapper_tracks_roundtrip(tmp_path):
    import copy
    from imaginery.actors import make_rig,skin_weights,deform_mesh,sample_motion
    vertices=np.array([[x,0,z] for z in [0,1,2] for x in [-.2,.2]])
    faces=np.array([[0,1,2],[1,3,2],[2,3,4],[3,5,4]])
    normals=np.tile([0,-1,0],(6,1));uv=np.array([[x,z/2] for z in [0,1,2] for x in [0,1]])
    rig=make_rig([{'id':'root','position':[0,0,0]}, {'id':'tip','parent':'root','position':[0,0,1]}])
    skin=skin_weights(vertices,faces,rig)
    actor={'entity_id':'surface','rig':rig,'skin':skin,'rest_mesh':{'vertices':vertices.tolist(),'faces':faces.tolist(),
           'normals':normals.tolist(),'uv':uv.tolist()},'pose':{'tip':{'euler_deg':[20,0,0]}},'root_translation':[.1,0,0],'motions':{}}
    for name,angle in [('bend',60),('swing',-45)]:
        actor['motions'][name]={'target_rig_identity':rig['identity'],'frames':[
            {'time':0,'pose':{},'root_translation':[0,0,0]},
            {'time':1,'pose':{'tip':{'euler_deg':[angle,0,0]}},'root_translation':[.2,.1,0]}]}
    source=scene(kind='mesh',position=[.5,.2,0],rotation=[5,10,15],scale=[1.2,.8,1.1],
                 params={'source_mesh':copy.deepcopy(actor['rest_mesh'])})
    source['actors']={'body':actor}
    source['timeline']['duration']=1
    source['timeline']['tracks']=[{'target':'surface','property':'position','keyframes':[
        {'time':0,'value':[.5,.2,0]},{'time':1,'value':[1.5,.4,.1]}]}]
    path=tmp_path/'actor.glb'
    report=export_glb(source,tmp_path,path,export_mode='animated',source_snapshot=source)
    assert report['skins']==1 and report['animations']==3
    assert report['native_actor_bindings'][0]['binding_preserved']
    doc,_,_=_read_gltf(path)
    consumer=tmp_path/'consumer';reopened=import_model(path,consumer,asset_id='native-actor')
    for name,clip in actor['motions'].items():
        animation=next(i for i,item in enumerate(doc['animations']) if item.get('extras',{}).get('imaginery_motion_id')==name)
        for t in [0,.17,.5,.83,1]:
            sample=sample_motion(clip,rig,t)
            deformed=deform_mesh(vertices,faces,rig,skin,sample['pose'],root_translation=sample['root_translation'])
            matrix=_entity_matrix(evaluate_timeline(source,t)['entities'][0])
            expected=np.asarray(deformed['vertices'])@matrix[:3,:3].T+matrix[:3,3]
            actual=evaluate_imported_clip(reopened,consumer,t,animation,False)
            observed=_read_ply(consumer/actual['entities'][0]['geometry']['path'])[0]
            assert np.allclose(observed,expected,atol=.000004),(name,t)
