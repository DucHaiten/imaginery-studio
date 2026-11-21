"""Public CLI/MCP contracts and actual task producer-consumer completion."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest

from imaginery.store import ProjectStore
from imaginery.service import StudioService,serve_mcp,tool_definitions
from imaginery.reconstruction import camera_model,project_points,rasterize_mesh


@pytest.fixture
def studio(tmp_path):
    s=StudioService(ProjectStore.create(tmp_path/'project'));yield s
    if s.recording.status().get('status') in {'recording','finalizing'}:s.recording.stop()
    s.manager.close()


def cli(studio,*args):
    env=dict(os.environ);env['PYTHONPATH']=os.pathsep.join(str(x) for x in sys.path if x)
    return subprocess.run([sys.executable,'-m','imaginery.cli','--project',str(studio.store.project_dir),*args],
                          capture_output=True,text=True,env=env,timeout=120)


def test_mcp_schema_and_cli_triangulate_actual_same_calibrated_points(studio):
    cameras={key:camera_model({'width':64,'height':64,'position':[x,-3,0],'target':[0,0,0],
                              'fx':60,'fy':60,'calibration':'test','scale_status':'metric_fixture'})
             for key,x in [('left',-.5),('right',.5)]}
    expected=np.array([[.1,.2,.3]])
    args={'cameras':cameras,'tracks':[{'id':'point','observations':[
        {'view_id':key,'xy':project_points(expected,camera)[0][0].tolist()} for key,camera in cameras.items()]}]}
    schema=next(row['inputSchema'] for row in tool_definitions() if row['name']=='reconstruction_triangulate')
    assert schema['properties']['cameras']['type']=='object'
    messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
              {'jsonrpc':'2.0','method':'notifications/initialized'},
              {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'reconstruction_triangulate','arguments':args}}]
    output=io.StringIO();serve_mcp(studio,io.StringIO('\n'.join(json.dumps(x) for x in messages)+'\n'),output)
    result=json.loads(output.getvalue().splitlines()[-1])['result']
    assert not result['isError']
    mcp=json.loads(result['content'][0]['text'])
    process=cli(studio,'command','reconstruction.triangulate','--args',json.dumps(args))
    assert process.returncode==0,process.stderr
    command=json.loads(process.stdout)
    assert np.allclose(mcp['points'][0]['xyz'],expected[0],atol=1e-8)
    assert command['points']==mcp['points']


def test_cli_candidate_is_distinct_from_failure_and_status_query(studio,tmp_path):
    studio.call('entity.add',{'id':'head','kind':'box'})
    studio.call('workflow.configure',{'goal':{'intent':'Include a head and neck','required_parts':['head','neck']}})
    target=tmp_path/'asset.glb';target.write_bytes(b'old')
    candidate=cli(studio,'export','glb',str(target))
    assert candidate.returncode==2,candidate.stderr
    response=json.loads(candidate.stdout)
    assert response['status']=='candidate' and Path(response['path']).is_file() and target.read_bytes()==b'old'
    status=cli(studio,'command','workflow.status')
    assert status.returncode==0 and json.loads(status.stdout)['status']=='needs_repair'
    invalid=cli(studio,'command','entity.update','--args','{"id":"missing","patch":{}}')
    assert invalid.returncode==1


def test_advertised_ik_target_array_reaches_actual_rig(studio):
    made=studio.call('actor.rig',{'actor_id':'chain','body_plan':'chain','height_m':1.5,'radius_m':.1,'joint_count':4})
    actor=studio.store.source['actors']['chain'];tip=actor['rig']['joints'][-1]
    args={'actor_id':'chain','targets':[{'joint_id':tip['id'],'position':tip['rest_position']}],'tolerance_m':.001}
    schema=next(row['inputSchema'] for row in tool_definitions() if row['name']=='actor_ik')
    assert schema['properties']['targets']['type']=='array'
    answer=studio.call('actor.ik',args)
    assert answer['status']=='solved',answer
    assert answer['targets'][0]['error_m']<=.001


def test_task_infers_result_edges_before_parallel_scheduling(studio):
    studio.call('factory.build',{'spec':{'id':'value.double','pure':True,'effects':[]},
        'code':'def run(d):\n    return d["value"]*2\n',
        'qualification_cases':[{'input':{'value':2},'checks':[{'equals':4}]},{'input':{'value':3},'checks':[{'equals':6}]}]})
    task=studio.call('task.create',{'intent':'Compute a dependent result','steps':[
        {'id':'first','operation':'value.double','args':{'value':7}},
        {'id':'second','operation':'value.double','args':{'value':{'$result':'first.output'}}}]})
    done=studio.call('task.run',{'task_id':task['id'],'workers':2})
    assert done['status']=='completed' and done['results']['second']['output']==28
    with pytest.raises(ValueError,match='dependency cycle'):
        studio.call('task.create',{'intent':'Preserve a malformed dependency','steps':[
            {'id':'one','operation':'value.double','args':{'value':{'$result':'two.output'}}},
            {'id':'two','operation':'value.double','args':{'value':{'$result':'one.output'}}}]})


def test_reference_task_keeps_target_identity_and_measured_criteria(studio):
    vertices=np.array([[.45,0,0],[-.45,0,0],[0,.3,0],[0,-.3,0],[0,0,.65],[0,0,-.65]])
    faces=np.array([[0,2,4],[2,1,4],[1,3,4],[3,0,4],[2,0,5],[1,2,5],[3,1,5],[0,3,5]])
    images=[]
    for index,position in enumerate([[0,-3,0],[3,0,0]]):
        camera=camera_model({'width':48,'height':48,'position':position,'target':[0,0,0],
                             'fx':45,'fy':45,'calibration':'test','scale_status':'metric_fixture'})
        mask=rasterize_mesh(vertices,faces,camera)['mask'];rgba=np.zeros((48,48,4),np.uint8)
        rgba[mask]=[180,80,50,255];path=studio.store.project_dir/('view-'+str(index)+'.png');Image.fromarray(rgba).save(path)
        images.append({'id':'view-'+str(index),'path':str(path),'camera':camera})
    # Small native frames exercise the retained control/identity contract.
    # This fixture does not qualify portrait detail or visual production quality.
    task=studio.call('task.create',{'intent':'Reconstruct this measured object','profile':'reference','target_id':'chosen_target',
        'goal':{'record_process':True,'observation_settings':{'width':64,'height':64,'spp':2}},
        'images':images,'args':{'provider':'object','resolution':32,'bounds':[[-.6,-.45,-.8],[.6,.45,.8]],
                              'criteria':{'min_silhouette_iou':.8,'max_boundary_p95_px':4}}})
    done=studio.call('task.run',{'task_id':task['id']})
    # The default production path retains numeric fidelity, actual native
    # observations and a separate outstanding visual-review obligation.
    assert done['status']=='needs_repair'
    assert [step['id'] for step in done['steps']]==['verify','publish_model','publish_portable']
    verified=studio.call('verification.status',{'loop_id':done['verification_loop']['loop_id']})
    assert verified['current_gate']=='visual_review' and not verified['accepted']
    assert verified['gates']['reconstruct']['status']==verified['gates']['observe']['status']=='accepted'
    assert verified['outputs']['reconstruct']['entity_id']=='chosen_target'
    assert studio.store.source['reference_pipeline']['criteria']=={'min_silhouette_iou':.8,'max_boundary_p95_px':4}
    references=[json.loads(Path(row['path']).read_text()) for row in verified['receipt_index'].values()
                if row['gate_id']=='reconstruct' and row['phase']=='check']
    assert len([row for row in references if row['check_id']=='reference.actual' and row['result']['status']=='PASS'])==2
    assert all(done['items'][key]['status']=='pending' for key in ('publish_model','publish_portable'))
    assert not (studio.store.project_dir/'exports'/'chosen_target.glb').exists()
    recording=studio.call('recording.status')
    assert recording['status']=='recording'
    events=[json.loads(line) for line in (Path(recording['manifest_path']).parent/'events.jsonl').read_text().splitlines()]
    captured={e['payload']['id'] for e in events if e['event']=='native.job' and e['payload'].get('status') in {'completed','completed_stale'}}
    # Each asset-view camera is an explicit override of the live editor camera;
    # its completed native job is checked against that retained view contract.
    assert captured==set(verified['outputs']['observe']['job_ids']) and len(captured)==7


def test_task_waits_for_actual_async_video_and_rechecks_output_bytes(studio,tmp_path):
    studio.call('entity.add',{'id':'object','kind':'sphere','params':{'radius':.4}})
    video=tmp_path/'task.mp4'
    task=studio.call('task.create',{'intent':'Encode one actual native video frame','steps':[
        {'id':'video','operation':'export.video','args':{'path':str(video),'wait':False,'settings':{
            'width':24,'height':24,'spp':1,'fps':2,'duration':.5,'reconstruction':'off','denoise':False,'warmup_frames':0}}}]})
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='completed' and video.is_file(),done
    assert done['results']['video']['status']=='completed'
    assert str(video) in done['items']['video']['artifact_hashes']
    video.write_bytes(b'corrupted after completion')
    repaired=studio.call('task.run',{'task_id':task['id'],'resume':True})
    assert repaired['status']=='completed' and repaired['invalidated_steps']==['video']
    assert video.read_bytes()!=b'corrupted after completion'


def test_task_resume_invalidates_when_builtin_dependency_implementation_changes(studio,monkeypatch):
    import imaginery.capabilities as capabilities
    runtime={'hash':'dependency-version-one'}
    monkeypatch.setattr(capabilities,'implementation_hash',lambda:runtime['hash'])
    args={'vertices':[[0,0,0],[1,0,0],[0,1,0],[0,0,2],[1,0,2],[0,1,2]],
          'faces':[[0,1,2],[3,4,5]]}
    task=studio.call('task.create',{'intent':'Measure these two actual mesh surfaces','steps':[
        {'id':'measure','operation':'geometry.intersections','args':args}]})
    initial=studio.call('capability.resolve',{'operation':'geometry.intersections'})
    first=studio.call('task.run',{'task_id':task['id']})
    assert first['status']=='completed' and first['results']['measure']['intersections']==0
    cached=studio.call('task.run',{'task_id':task['id'],'resume':True})
    assert len(cached['items']['measure']['attempts'])==1
    runtime['hash']='dependency-version-two'
    changed=studio.call('capability.resolve',{'operation':'geometry.intersections'})
    assert changed['query_basis']!=initial['query_basis']
    repeated=studio.call('task.run',{'task_id':task['id'],'resume':True})
    assert repeated['status']=='completed' and repeated['invalidated_steps']==['measure']
    assert len(repeated['items']['measure']['attempts'])==2


def test_task_preserves_declared_operations_and_rejects_a_partial_plan(studio):
    intent='Measure source structure and actual surface intersections'
    required=['scene.validate','geometry.intersections']
    revision=studio.store.source['revision']
    with pytest.raises(ValueError,match='omits required operations: geometry.intersections'):
        studio.call('task.create',{'intent':intent,'goal':{'required_operations':required},'steps':[
            {'id':'source','operation':'scene.validate','args':{}}]})
    assert studio.store.source['revision']==revision
    task=studio.call('task.create',{'intent':intent,'goal':{'required_operations':required},'steps':[
        {'id':'source','operation':'scene.validate','args':{}},
        {'id':'mesh','operation':'geometry.intersections','required':False,'args':{
            'vertices':[[0,0,0],[1,0,0],[0,1,0]],'faces':[[0,1,2]]}}]})
    assert task['original_requirements']==required and task['steps'][1]['required'] is True
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='completed' and all(item['status']=='completed' for item in done['items'].values())
    with pytest.raises(ValueError,match='Required goal operations cannot be removed'):
        studio.call('workflow.configure',{'goal':{'required_operations':['scene.validate']}})
    assert studio.store.source['workflow']['goal']['required_operations']==required


def test_recorded_task_closes_actual_capture_before_accepting_the_goal(studio):
    task=studio.call('task.create',{'intent':'Create and record an editable vector','goal':{'record_process':True},
        'steps':[{'id':'vector','operation':'media.vector','args':{'width':40,'height':30,'shapes':[
            {'type':'rect','x':3,'y':4,'width':20,'height':10,'fill':'#c05040'}]}},
            {'id':'accept','operation':'workflow.check','depends_on':['vector']}]})
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='completed',done
    assert done['acceptance']['status']=='accepted' and Path(done['results']['vector']['path']).is_file()
    recording=studio.call('recording.status')
    assert recording['status']=='completed' and not recording['open_operations']
    assert recording['media']['validation']['decoded_frames']>0
    events=[json.loads(line) for line in (Path(recording['manifest_path']).parent/'events.jsonl').read_text().splitlines()]
    operations=[e['payload']['name'] for e in events if e['event']=='operation.begin']
    assert 'media.vector' in operations and 'workflow.observe' in operations
    assert any(e['event']=='task.run.begin' for e in events)
    assert studio.call('workflow.check',{'observe':False})['status']=='accepted'
    movie=Path(recording['media']['path']);original=movie.read_bytes();movie.write_bytes(original+b'changed')
    assert studio.call('workflow.status')['status']=='pending'
    movie.write_bytes(original)
    assert studio.call('workflow.check',{'observe':False})['status']=='accepted'
    capture=json.loads((Path(recording['manifest_path']).parent/'captures.jsonl').read_text().splitlines()[0])
    frame=Path(capture['path']);frame.write_bytes(frame.read_bytes()+b'changed')
    assert studio.call('workflow.status')['status']=='pending'


@pytest.mark.parametrize('kind',['glb','video'])
def test_recorded_task_publishes_the_same_validated_candidate_after_capture_closes(studio,tmp_path,kind):
    target=tmp_path/('recorded.glb' if kind=='glb' else 'recorded.mp4');target.write_bytes(b'previous delivery')
    options={'path':str(target)}
    if kind=='video':options['settings']={'width':24,'height':24,'spp':1,'fps':2,'duration':.5,'reconstruction':'off','denoise':False,'warmup_frames':0}
    task=studio.call('task.create',{'intent':'Create, record and deliver this object','goal':{'record_process':True},
        'steps':[{'id':'object','operation':'entity.add','args':{'id':'recorded','kind':'sphere','params':{'radius':.4}}},
                 {'id':'export','operation':'export.'+kind,'args':options,'depends_on':['object']}]})
    produced=studio.call('task.run',{'task_id':task['id'],'max_steps':2})
    assert produced['status']=='ready' and produced['items']['export']['status']=='produced_pending_delivery',produced
    pending=produced['items']['export']['pending_publication']
    original_receipt=json.loads(Path(pending['receipt_path']).read_text())
    assert target.read_bytes()==b'previous delivery' and original_receipt['status']=='candidate'
    done=studio.call('task.run',{'task_id':task['id'],'resume':True})
    assert done['status']=='completed',done
    exported=done['results']['export'];receipt=json.loads(Path(str(target)+'.receipt.json').read_text())
    assert receipt['status']=='completed' and receipt['acceptance']['status']=='accepted'
    assert done['items']['export']['publication']['sha256']==receipt['sha256']==original_receipt['sha256']
    assert len(done['items']['export']['attempts'])==1
    assert target.read_bytes()!=b'previous delivery' and studio.call('recording.status')['status']=='completed'
    assert exported['status']=='completed'
    if kind=='glb':assert target.read_bytes()[:4]==b'glTF'
    else:
        job=studio.call('render.status',{'job_id':exported['id']})
        assert job['status']=='completed' and job['result']['output_path']==str(target)
        assert job['result']['media_validation']['decoded_frames']==1
    repeated=studio.call('workflow.publish',pending)
    assert repeated['status']=='completed' and repeated['sha256']==receipt['sha256']


def test_recording_does_not_hide_an_unmet_geometry_goal_during_candidate_delivery(studio,tmp_path):
    target=tmp_path/'incomplete.glb';target.write_bytes(b'previous delivery')
    task=studio.call('task.create',{'intent':'Deliver a head and a neck with the process recorded',
        'goal':{'record_process':True,'required_parts':['head','neck']},'steps':[
            {'id':'head','operation':'entity.add','args':{'id':'head','kind':'sphere'}},
            {'id':'export','operation':'export.glb','args':{'path':str(target)},'depends_on':['head']}]})
    done=studio.call('task.run',{'task_id':task['id']})
    assert done['status']=='needs_repair' and done['items']['export']['status']=='failed'
    assert target.read_bytes()==b'previous delivery'
    assert any((tmp_path/'candidates').glob('*.glb'))
