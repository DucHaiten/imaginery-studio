"""Ordinary-source workflow gates and real native-observation acceptance tests."""
import copy
import json
from pathlib import Path
import pytest
from PIL import Image

from imaginery.store import ProjectStore,evaluate_timeline
from imaginery.workflow import ProjectWorkflow,effect_report
from imaginery.provenance import source_basis,file_sha256


def project(tmp_path):
    store=ProjectStore.create(tmp_path/'scene','Workflow regression')
    store.execute('entity.add',{'id':'head','kind':'box','position':[0,0,1],'params':{'size':[1,.8,1]}})
    return store


def candidate_glb(store,path):
    from imaginery.snapshot import prepare_snapshot
    from imaginery.assets import export_glb
    export_glb(prepare_snapshot(store.snapshot(),store.project_dir),store.project_dir,path)
    return {'consumer':'native export and independent glTF decode','sha256':file_sha256(path)}


def test_required_fail_unknown_and_optional_fail_unknown_are_distinct(tmp_path):
    store=project(tmp_path)
    store.execute('workflow.configure',{'goal':{'intent':'Head and neck','required_parts':['head','neck']},'criteria':[
        {'id':'optional.provider','kind':'custom','required':False},
        {'id':'optional.ornament','kind':'parts','parts':['ornament'],'required':False}]})
    workflow=ProjectWorkflow(store);report=workflow.evaluate()
    assert report['status']=='needs_repair'
    assert {r['id']:r['outcome'] for r in report['criteria']}['goal.parts']=='FAIL'
    store.execute('entity.add',{'id':'neck','kind':'cylinder','position':[0,0,.3],'params':{'radius':.3,'length':.6}})
    accepted=workflow.evaluate();assert accepted['status']=='accepted'
    outcomes={r['id']:r['outcome'] for r in accepted['criteria']}
    assert outcomes['optional.provider']=='UNKNOWN' and outcomes['optional.ornament']=='FAIL'
    assert outcomes['source.geometry']=='PASS'
    store.execute('workflow.configure',{'criteria':[{'id':'required.reference','kind':'likeness','required':True}]})
    assert workflow.status()['status']=='pending'
    assert workflow.evaluate()['status']=='incomplete'
    with pytest.raises(ValueError,match='required criterion'):
        store.execute('workflow.configure',{'criteria':[{'id':'required.reference','kind':'likeness','required':False}]})


def test_source_replace_cannot_remove_goal_and_native_invariants(tmp_path):
    store=project(tmp_path);store.execute('workflow.configure',{'goal':{'intent':'Retain this goal','required_parts':['head','neck']}})
    contract=copy.deepcopy(store.source['workflow']);proposal=store.snapshot();proposal.pop('workflow')
    store.execute('source.replace',{'source':proposal})
    assert store.source['workflow']==contract
    before=store.snapshot();history=copy.deepcopy(store.history)
    proposal=store.snapshot();proposal['workflow']['criteria']=[]
    with pytest.raises(ValueError):store.execute('source.replace',{'source':proposal})
    assert store.source==before and store.history==history
    fresh=ProjectStore.create(tmp_path/'fresh');proposal=fresh.snapshot()
    proposal['workflow']={'schema_version':1,'goal':{},'criteria':[{'id':'fake','kind':'ncl','required':True}]}
    with pytest.raises(ValueError,match='invariants'):fresh.execute('source.replace',{'source':proposal})


def test_scoped_repair_failure_preserves_source_history_journal_and_redo(tmp_path):
    store=project(tmp_path);store.execute('entity.add',{'id':'neck','kind':'box'})
    store.execute('workflow.configure',{'goal':{'intent':'Local head adjustment'}})
    store.execute('repair.begin',{'contract':{'allowed_targets':{'head':['position']},'protected_targets':['neck']}},expected_revision=store.source['revision'])
    before=store.snapshot();history=copy.deepcopy(store.history);redo=copy.deepcopy(store.redo_stack)
    journal=(store.project_dir/'history/journal.ndjson').read_bytes()
    with pytest.raises(ValueError):store.undo()
    assert store.source==before and store.history==history and store.redo_stack==redo
    assert (store.project_dir/'history/journal.ndjson').read_bytes()==journal
    with pytest.raises(ValueError,match='protected/out-of-scope'):
        store.execute('entity.update',{'id':'neck','patch':{'position':[0,0,.3]}})
    assert store.source==before and store.history==history
    with pytest.raises(ValueError,match='Finish the active repair'):store.execute('workflow.configure',{'new_goal':True,'goal':{'intent':'Different'}})
    store.execute('entity.update',{'id':'head','patch':{'position':[.1,0,1]}})
    store.undo();assert store.entity('head')['position']==[0,0,1]
    store.redo();assert store.entity('head')['position']==[.1,0,1]
    assert store.source['workflow']['active_repair']['expected_revision']==store.source['revision']
    store.execute('repair.end',{},expected_revision=store.source['revision'])
    before=store.snapshot();history=copy.deepcopy(store.history)
    with pytest.raises(ValueError,match='expired repair'):store.undo()
    assert store.source==before and store.history==history


def test_step_exact_key_boundary_and_reference_cleanup(tmp_path):
    store=project(tmp_path);store.execute('entity.add',{'id':'child','kind':'box','parent':'head'})
    for time,value in [(0,[0,0,1]),(1,[1,0,1]),(2,[2,0,1])]:
        store.execute('timeline.key',{'target':'head','property':'position','time':time,'value':value,'interpolation':'STEP'})
    assert evaluate_timeline(store.snapshot(),.999)['entities'][0]['position']==[0,0,1]
    assert evaluate_timeline(store.snapshot(),-.025)['entities'][0]['position']==[0,0,1]
    assert evaluate_timeline(store.snapshot(),1)['entities'][0]['position']==[1,0,1]
    assert evaluate_timeline(store.snapshot(),1.999)['entities'][0]['position']==[1,0,1]
    with pytest.raises(ValueError,match='Authored timeline time'):store.execute('timeline.set',{'time':-.025})
    store.execute('timeline.key',{'target':'child','property':'position','time':0,'value':[0,0,0]})
    store.execute('timeline.clip',{'clip':{'id':'child-clip','import_record':'unused-import.json','asset_id':'test','entity_ids':['child']}})
    store.execute('entity.remove',{'id':'head'})
    assert not store.source['entities'] and not store.source['timeline']['tracks'] and not store.source['timeline']['clips']
    before=store.snapshot()
    with pytest.raises(ValueError,match='target'):store.execute('timeline.key',{'target':'missing','property':'position','time':0,'value':[0,0,0]})
    assert store.source==before
    with pytest.raises(ValueError,match='shape'):store.execute('timeline.key',{'target':'camera','property':'position','time':0,'value':[0,1]})


def test_assets_source_and_implementation_identity_invalidate_receipts(tmp_path,monkeypatch):
    store=project(tmp_path);image=store.project_dir/'reference.png';Image.new('RGB',(8,8),'red').save(image)
    store.execute('reference.add',{'path':'reference.png'});workflow=ProjectWorkflow(store)
    assert workflow.evaluate()['status']=='accepted'
    Image.new('RGB',(8,8),'blue').save(image)
    assert workflow.status()['status']=='pending'
    assert workflow.evaluate()['status']=='accepted'
    store.execute('entity.update',{'id':'head','patch':{'position':[.1,0,1]}})
    assert workflow.status()['status']=='pending'
    assert workflow.evaluate()['status']=='accepted'
    import imaginery.provenance as provenance
    actual=provenance.implementation_hash()
    # Negative test of a changed implementation witness, never a mocked PASS.
    monkeypatch.setattr(provenance,'implementation_hash',lambda:actual+'-changed')
    assert workflow.status()['status']=='pending'


def test_receipt_integrity_and_unavailable_recording_temporal_providers(tmp_path):
    store=project(tmp_path)
    store.execute('workflow.configure',{'criteria':[
        {'id':'capture','kind':'recording','required':True},
        {'id':'motion','kind':'temporal','required':True,'observed_intervals':[[0,100]]}]})
    workflow=ProjectWorkflow(store);report=workflow.evaluate();assert report['status']=='incomplete'
    assert all(r['outcome']=='UNKNOWN' for r in report['criteria'] if r['id'] in {'capture','motion'})
    path=workflow.folder/'latest.json';forged=json.loads(path.read_text());forged['status']='accepted';path.write_text(json.dumps(forged))
    assert workflow.status()['status']=='invalid_evidence'


def test_unimplemented_criterion_parameters_are_not_silently_passed(tmp_path):
    store=project(tmp_path)
    store.execute('workflow.configure',{'criteria':[{'id':'assertion','kind':'geometry','required':True,'minimum_feature_size_m':.002}]})
    report=ProjectWorkflow(store).evaluate()
    assert report['status']=='incomplete'
    criterion=next(item for item in report['criteria'] if item['id']=='assertion')
    assert criterion['outcome']=='UNKNOWN' and criterion['measurement']['unsupported_parameters']==['minimum_feature_size_m']


def test_finalization_keeps_old_publication_for_failed_unknown_or_stale_input(tmp_path):
    store=project(tmp_path);workflow=ProjectWorkflow(store);target=tmp_path/'approved.glb';target.write_bytes(b'old publication')
    store.execute('workflow.configure',{'goal':{'required_parts':['head','neck']}})
    candidate=tmp_path/'private.glb';validation=candidate_glb(store,candidate);basis=source_basis(store.snapshot(),store.project_dir)
    result=workflow.finalize(candidate,'glb',observed_validation=validation,input_basis=basis,publish_to=target)
    assert result['status']=='candidate' and not result['stale'] and candidate.is_file()
    assert target.read_bytes()==b'old publication'
    store.execute('entity.add',{'id':'neck','kind':'box','position':[0,0,.2]})
    stale=workflow.finalize(candidate,'glb',observed_validation=validation,input_basis=basis,publish_to=target)
    assert stale['status']=='candidate' and stale['stale'] and stale['acceptance']['status']=='stale'
    assert target.read_bytes()==b'old publication'
    candidate=tmp_path/'fresh.glb';validation=candidate_glb(store,candidate);basis=source_basis(store.snapshot(),store.project_dir)
    done=workflow.finalize(candidate,'glb',observed_validation=validation,input_basis=basis,publish_to=target)
    assert done['status']=='completed' and done['path']==str(target) and not candidate.exists()
    assert target.read_bytes()[:4]==b'glTF'
    preserved=target.read_bytes();candidate=tmp_path/'bad.glb';validation=candidate_glb(store,candidate);candidate.write_bytes(b'changed')
    with pytest.raises(ValueError,match='bytes differ'):workflow.finalize(candidate,'glb',observed_validation=validation,input_basis=basis,publish_to=target)
    assert target.read_bytes()==preserved


def test_field_dependency_effect_includes_geometry_with_default_material_binding(tmp_path):
    store=project(tmp_path);before=store.snapshot();before['entities'][0]['params']['field_binding']={'field':'peel'}
    after=copy.deepcopy(before);after['materials']['default']['fields']={'peel':{'amount':.5}}
    changed=effect_report(before,after)
    assert {'geometry','material'}<=set(changed['changed_domains'])
    assert {'collider','render','export'}<=set(changed['invalidated_domains'])


def test_native_asset_goal_runs_all_views_missing_neck_candidate_then_accepts(tmp_path):
    from imaginery.service import StudioService
    store=project(tmp_path);service=StudioService(store)
    try:
        store.execute('workflow.configure',{'goal':{'intent':'Head and neck test assembly','profile':'asset','required_parts':['head','neck']},'criteria':[
            {'id':'optional.likeness','kind':'likeness','required':False},
            {'id':'optional.detail','kind':'parts','parts':['unrequested_detail'],'required':False}]})
        target=tmp_path/'complete.glb';target.write_bytes(b'preserved publication')
        first=service.call('export.glb',{'path':str(target)})
        assert first['status']=='candidate' and target.read_bytes()==b'preserved publication'
        outcomes={r['id']:r['outcome'] for r in first['acceptance']['criteria']}
        assert outcomes['goal.parts']=='FAIL' and outcomes['goal.views']=='PASS'
        first_jobs=list((store.project_dir/'renders').glob('*/job.json'));assert len(first_jobs)==7
        store.execute('entity.add',{'id':'neck','kind':'cylinder','position':[0,0,.3],'params':{'radius':.3,'length':.6}})
        result=service.call('export.glb',{'path':str(target)})
        assert result['status']=='completed' and target.read_bytes()[:4]==b'glTF'
        report=result['acceptance'];assert report['status']=='accepted'
        outcomes={r['id']:r['outcome'] for r in report['criteria']}
        assert outcomes['optional.likeness']=='UNKNOWN' and outcomes['optional.detail']=='FAIL'
        view=next(r for r in report['criteria'] if r['kind']=='views')
        assert len(view['measurement']['observations'])==7
        assert all(o['producer']=='native_render_worker' for o in view['measurement']['observations'])
        jobs=list((store.project_dir/'renders').glob('*/job.json'));assert len(jobs)==14
        assert service.call('workflow.check')['status']=='accepted'
        assert len(list((store.project_dir/'renders').glob('*/job.json')))==14
        Path(view['measurement']['observations'][0]['image']).write_bytes(b'edited after render')
        assert service.workflow.status()['status']=='pending'
        assert service.workflow.evaluate()['status']=='incomplete'
    finally:service.manager.close()


def test_native_camera_track_override_pose_change_and_retained_input_tamper(tmp_path):
    from imaginery.service import StudioService
    store=project(tmp_path);image=store.project_dir/'input-reference.png';Image.new('RGB',(8,8),'red').save(image)
    store.execute('reference.add',{'path':image.name})
    for time,x in [(0,0),(1,.4)]:
        store.execute('timeline.key',{'target':'head','property':'position','time':time,'value':[x,0,1],'interpolation':'STEP'})
        store.execute('timeline.key',{'target':'camera','property':'position','time':time,'value':[10+x,0,2]})
    store.execute('timeline.set',{'time':0,'evaluate':True})
    views=[{'id':'front','camera':{'position':[0,-4,1.2],'target':[0,0,1],'up':[0,0,1],'fov':45}},
           {'id':'back','camera':{'position':[0,4,1.2],'target':[0,0,1],'up':[0,0,1],'fov':45}}]
    store.execute('workflow.configure',{'goal':{'intent':'Animated pose coverage','views':views}})
    service=StudioService(store)
    try:
        first=service.call('workflow.check');assert first['status']=='accepted'
        store.execute('timeline.set',{'time':1})
        assert service.workflow.evaluate()['status']=='incomplete'
        second=service.call('workflow.check');assert second['status']=='accepted'
        assert len(list((store.project_dir/'renders').glob('*/job.json')))==4
        observations=next(r for r in second['criteria'] if r['kind']=='views')['measurement']['observations']
        assert all(o['timeline']=={'time':1,'evaluate':True} for o in observations)
        for observation in observations:
            expected=next(v['camera'] for v in views if v['id']==observation['view_id'])
            assert observation['camera']['position']==expected['position']
            snapshot=next(Path(item['path']) for item in observation['artifacts'] if Path(item['path']).name=='snapshot.json')
            retained=json.loads(snapshot.read_text());assert retained['entities'][0]['position']==[.4,0,1]
        manifest=Path(observations[0]['retained_manifests'][0]);retained=json.loads(manifest.read_text())
        Path(retained['files'][0]['path']).write_bytes(b'tampered retained dependency')
        assert service.workflow.status()['status']=='pending'
    finally:service.manager.close()


def test_native_video_temporal_provider_and_negative_shutter_preroll(tmp_path):
    from imaginery.service import StudioService
    store=project(tmp_path)
    store.execute('camera.set',{'position':[2,-3,2],'target':[0,0,1]})
    for time,x in [(0,0),(1,.5)]:store.execute('timeline.key',{'target':'head','property':'position','time':time,'value':[x,0,1]})
    store.execute('workflow.configure',{'goal':{'intent':'One second native timeline'},'criteria':[
        {'id':'encoded.timeline','kind':'temporal','required':True,'provider':'encoded_video_integrity','fps':2,'duration_seconds':1,'interval':[0,1]}]})
    service=StudioService(store)
    try:
        assert service.workflow.evaluate()['status']=='incomplete'
        result=service.call('export.video',{'path':str(tmp_path/'timeline.mp4'),'wait':True,'timeout':180,
            'settings':{'width':32,'height':32,'fps':2,'duration':1,'start':0,'spp':2,'batch_spp':1,
                        'reconstruction':'off','temporal_samples':2,'shutter':.1,'warmup_frames':0,'denoise':False}})
        assert result['status'] in {'completed','completed_stale'},result
        report=result['result'];assert report['goal_status']=='completed',report
        media=report['media_validation'];assert media['status']=='passed' and media['decoded_frames']==2
        frame=json.loads(Path(report['frames'][0]['metadata']).read_text())
        assert frame['motion_blur']['samples'][0]['time']==pytest.approx(-.025)
        assert frame['motion_blur']['samples'][1]['time']==pytest.approx(.025)
        acceptance=service.workflow.status();assert acceptance['status']=='accepted'
        criterion=next(r for r in acceptance['criteria'] if r['id']=='encoded.timeline')
        assert criterion['outcome']=='PASS' and criterion['measurement']['provider']=='encoded_video_integrity'
        assert 'no flicker or motion-quality' in criterion['measurement']['observation']['scope']
        Path(report['output_path']).write_bytes(b'changed encoded bytes')
        assert service.workflow.status()['status']=='pending'
        assert service.workflow.evaluate()['status']=='incomplete'
    finally:service.manager.close()
