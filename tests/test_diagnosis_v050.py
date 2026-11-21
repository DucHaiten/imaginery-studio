import copy
import json
import os
from pathlib import Path
import pytest
from imaginery.diagnosis import minimax_overlap
from imaginery.provenance import file_sha256
from imaginery.service import StudioService
from imaginery.store import ProjectStore


@pytest.fixture
def studio(tmp_path):
    service=StudioService(ProjectStore.create(tmp_path/'project'))
    for entity in [
        {'id':'frame','kind':'box','position':[2,0,0],'params':{'size':[.1,.1,.1]}},
        {'id':'a','kind':'box','parent':'frame','position':[1,0,0],'params':{'size':[1,1,1]}},
        {'id':'b','kind':'box','parent':'frame','position':[-1,0,0],'params':{'size':[1,1,1]}}]:
        service.call('entity.add',{'entity':entity})
    yield service
    service.manager.close()


def create(service,**extra):
    return service.call('diagnosis.create',{'observations':[
        {'id':'a','entity_id':'a','local_point':[0,0,0],'expected_world':[1,0,0],'tolerance_m':1e-12,'role':'original_failure'},
        {'id':'b','entity_id':'b','local_point':[0,0,0],'expected_world':[-1,0,0],'tolerance_m':1e-12,'role':'affected_parent_neighbor'}],**extra})


def model(service):
    path=service.store.project_dir/'matrix-envelope.json'
    path.write_text(json.dumps({'scope':'finite scalar prediction model supplied before actual probe',
        'unit':'m','uncertainty':'closed endpoints; unmodelled hypotheses stay universal'}))
    return {'path':str(path),'sha256':file_sha256(path)}


def intervention(service,*,parent=True):
    return {'id':'reset-frame' if parent else 'move-one-child',
        'patch':{'entity_id':'frame' if parent else 'a','field':'position','value':[0,0,0] if parent else [-1,0,0]},
        'measurement_id':'a','axis':0,'cost':1,'model_evidence':model(service),
        'predictions':{'transform:frame':[.9,1.1],'transform:a':[2.9,3.1],'transform:b':[4.9,5.1]}}


def trial(service,diagnosis,test):
    plan=service.call('diagnosis.plan',{'diagnosis_id':diagnosis['id'],'interventions':[test]})
    assert plan['status']=='probe_selected'
    return service.call('diagnosis.execute',{'diagnosis_id':diagnosis['id'],'plan_id':plan['id']})


def test_uncertain_means_and_touching_endpoints_never_claim_perfect_discrimination():
    uncertain=minimax_overlap({'a':[-.1,.1],'b':[-.099,.101]},['a','b'])
    assert uncertain['worst_remaining']==2
    touching=minimax_overlap({'a':[-1,0],'b':[0,1]},['a','b'])
    assert touching['worst_remaining']==2
    disjoint=minimax_overlap({'a':[-2,-1],'b':[1,2]},['a','b','no-envelope'])
    assert disjoint['worst_remaining']==2
    assert disjoint['enclosures']['no-envelope'] is None
    with pytest.raises(ValueError):minimax_overlap({'a':[0,float('nan')]},['a'])


def test_source_dependency_is_only_a_hypothesis_and_missing_enclosure_opens_inquiry(studio):
    diagnosis=create(studio)
    assert set(diagnosis['remaining_hypotheses'])=={'transform:frame','transform:a','transform:b','unknown-H'}
    assert all(h['status']=='hypothesis' for h in diagnosis['contract']['hypotheses'] if h['id']!='unknown-H')
    test=intervention(studio);test.pop('model_evidence')
    plan=studio.call('diagnosis.plan',{'diagnosis_id':diagnosis['id'],'interventions':[test]})
    assert plan['status']=='requires_inquiry' and plan['selected'] is None
    assert plan['evaluated'][0]['prediction']['worst_remaining']==4
    test['true_cause']='frame'
    with pytest.raises(ValueError,match='true-cause'):studio.call('diagnosis.plan',{'diagnosis_id':diagnosis['id'],'interventions':[test]})


def test_actual_shared_frame_repair_checks_all_original_points_and_reuses_normal_store(studio):
    diagnosis=create(studio);before=studio.store.snapshot()
    actual=trial(studio,diagnosis,intervention(studio))
    assert studio.store.snapshot()==before
    assert actual['measurement']['process_id']!=os.getpid()
    assert actual['measurement']['received_fields']==['patch','points','source']
    assert actual['measurement']['prediction_or_target_received'] is False
    assert file_sha256(actual['measurement']['native_provider']['path'])==actual['measurement']['native_provider']['sha256']
    assert actual['measurement']['points']=={'a':[1.,0.,0.],'b':[-1.,0.,0.]}
    repaired=studio.call('diagnosis.repair',{'diagnosis_id':diagnosis['id'],'trial_id':actual['id'],'apply':True})
    assert repaired['status']=='completed' and repaired['applied'] and all(x['passed'] for x in repaired['checks'])
    assert next(e for e in studio.store.source['entities'] if e['id']=='frame')['position']==[0,0,0]
    assert 'unknown-H' in repaired['remaining_hypotheses']


def test_cosmetic_child_repair_fails_unchanged_neighbor_and_cannot_be_published(studio):
    diagnosis=create(studio);before=studio.store.snapshot()
    actual=trial(studio,diagnosis,intervention(studio,parent=False))
    assert actual['measurement']['points']=={'a':[1.,0.,0.],'b':[1.,0.,0.]}
    candidate=studio.call('diagnosis.repair',{'diagnosis_id':diagnosis['id'],'trial_id':actual['id']})
    assert candidate['status']=='needs_repair' and not candidate['passed']
    assert candidate['checks'][0]['passed'] and not candidate['checks'][1]['passed']
    with pytest.raises(ValueError,match='every original observation'):
        studio.call('diagnosis.repair',{'diagnosis_id':diagnosis['id'],'trial_id':actual['id'],'apply':True})
    assert studio.store.snapshot()==before


def test_unexplained_observation_keeps_unknown_and_same_probe_cannot_be_relabelled(studio):
    diagnosis=create(studio);test=intervention(studio)
    test['predictions']={k:[lo+100,hi+100] for k,(lo,hi) in test['predictions'].items()}
    actual=trial(studio,diagnosis,test)
    assert actual['unexplained'] and actual['compatible_hypotheses']==['unknown-H']
    assert actual['status']=='requires_inquiry'
    test['id']='renamed';test['predictions']={}
    again=studio.call('diagnosis.plan',{'diagnosis_id':diagnosis['id'],'interventions':[test]})
    assert again['selected'] is None and not again['evaluated'][0]['admissible']


def test_old_native_presentation_keeps_old_source_and_ambiguous_contributors(studio):
    studio.call('material.update',{'id':'default','patch':{'type':'glass','transmission':1}})
    rendered=studio.call('render.start',{'settings':{'backend':'mitsuba','device':'cpu','width':40,'height':32,'spp':2},'wait':True})
    assert rendered['status']=='completed',rendered.get('error')
    old_revision=studio.store.source['revision']
    studio.call('entity.update',{'id':'frame','patch':{'position':[9,0,0]}})
    diagnosis=create(studio,context={'job_id':rendered['id']})
    assert diagnosis['contract']['presented']['source_revision']==old_revision
    assert set(diagnosis['contract']['presented']['ambiguity'])=={'reflection','alpha','motion_blur','lens_blur'}
    actual=trial(studio,diagnosis,intervention(studio))
    assert actual['measurement']['points']['b']==[-1.,0.,0.]
    # This contract was captured after the live edit, but its presented source
    # is older. It may not overwrite the newer live scene with an old repair.
    with pytest.raises(ValueError,match='Current scene differs'):
        studio.call('diagnosis.repair',{'diagnosis_id':diagnosis['id'],'trial_id':actual['id'],'apply':True})
    with pytest.raises(ValueError,match='exact retained job'):create(studio,context={'job_id':'latest'})


def test_model_and_plan_tampering_cannot_approve_an_execution(studio):
    diagnosis=create(studio);test=intervention(studio)
    plan=studio.call('diagnosis.plan',{'diagnosis_id':diagnosis['id'],'interventions':[test]})
    Path(test['model_evidence']['path']).write_text('changed predictor')
    with pytest.raises(ValueError,match='Prediction model changed'):
        studio.call('diagnosis.execute',{'diagnosis_id':diagnosis['id'],'plan_id':plan['id']})
    path=studio.store.project_dir/'history'/'diagnoses'/diagnosis['id']/(plan['id']+'.plan.json')
    changed=json.loads(path.read_text());changed['selected']['test']['patch']['value']=[100,0,0]
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError,match='plan changed'):
        studio.call('diagnosis.execute',{'diagnosis_id':diagnosis['id'],'plan_id':plan['id']})
