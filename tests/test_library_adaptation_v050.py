"""Real generated adapters, native assets and preserved project version changes."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest

from imaginery.capabilities import CapabilityRegistry
from imaginery.service import StudioService
from imaginery.store import ProjectStore,RevisionConflict,digest,evaluate_timeline
from imaginery.semantic_assets import SemanticLibrary


@pytest.fixture
def projects(tmp_path):
    services=[]
    def create(name):
        service=StudioService(ProjectStore.create(tmp_path/name));services.append(service);return service
    yield create
    for service in services:service.manager.close()


def _capture_shape(service,entry='support-v1'):
    service.call('entity.add',{'id':'support','kind':'box','rotation':[13,0,27],
        'position':[.3,-.7,.4],'params':{'size':[1.3,.7,2.1]}})
    return service.call('library.capture',{'id':entry,'entity_ids':['support'],
        'semantics':{'domain':'prop','roles':['support'],'state':'static','rights':{'adapt':True}}})


def _need(dimensions):
    return {'domain':'prop','roles':['support'],'state':'static','units':'m','frame':'Z_UP',
        'constraints':{'dimensions_m':dimensions}}


def _export_extents(service,path):
    import trimesh
    exported=service.call('export.glb',{'path':str(path)})
    assert exported['status']=='completed',exported
    model=trimesh.load(path,force='scene')
    # glTF consumers use Y up. Recover source X/Y/Z extents independently.
    return np.asarray(model.extents)[[0,2,1]]


def test_goal_resolves_missing_affine_adapter_then_reuses_body_in_new_project(projects,tmp_path):
    library=projects('library');original=_capture_shape(library)
    original_file=library.store.resolve(original['source_path']);original_bytes=original_file.read_bytes()
    first=projects('first');second=projects('second')
    needs=([2.3,1.8,.9],[.65,2.75,1.25]);outputs=[]
    for i,(service,dimensions) in enumerate(zip((first,second),needs)):
        result=service.call('library.resolve',{'source_project':str(library.store.project_dir),
            'need':_need(dimensions),'prefix':'adapted','offset':[3*i,-2*i,0]})
        assert result['status']=='completed' and result['adaptation'] is not None
        record=result['adaptation']['record'];proof=record['adaptation']
        assert proof['consumer_project_id']==service.store.source['id']
        assert proof['producers'][0]['creation']=='typed_finite_synthesis'
        assert all(x['passed'] for x in proof['checks'])
        assert all(x['process_exit_code']==0 for x in proof['executions'])
        assert np.allclose(_export_extents(service,tmp_path/('asset-'+str(i)+'.glb')),dimensions,rtol=1e-6,atol=1e-6)
        outputs.append(result)
    first_producer=outputs[0]['adaptation']['record']['adaptation']['producers'][0]
    second_producer=outputs[1]['adaptation']['record']['adaptation']['producers'][0]
    assert first_producer['candidate_id']==second_producer['candidate_id']
    provider=CapabilityRegistry(library.store).resolve({'operation':first_producer['id']})['provider']
    assert provider['state']=='QUALIFIED_NORMAL_REUSE'
    assert len({x['input_hash'] for x in provider['uses']})>=2
    assert original_file.read_bytes()==original_bytes
    assert first.store.source['id']!=second.store.source['id']
    # Removing the new body must reopen execution, including a cached asset.
    library.store.resolve(first_producer['path']).unlink()
    before=digest(second.store.snapshot())
    with pytest.raises((OSError,ValueError)):
        second.call('library.resolve',{'source_project':str(library.store.project_dir),'need':_need(needs[1]),'prefix':'extra'})
    assert digest(second.store.snapshot())==before


def test_incompatible_units_state_and_denied_adaptation_do_not_mutate_project(projects):
    library=projects('library');_capture_shape(library);consumer=projects('consumer')
    before=digest(consumer.store.snapshot())
    for patch in ({'units':'cm'},{'frame':'Y_UP'},{'state':'rigged'}):
        result=consumer.call('library.resolve',{'source_project':str(library.store.project_dir),'need':{**_need([2,3,4]),**patch}})
        assert result['status']=='requires_implementation'
        assert digest(consumer.store.snapshot())==before
    assert not (library.store.project_dir/'asset_library/adapters/length-ratio.json').exists()


def test_promoted_version_invalidates_two_dependents_and_migration_preserves_history(projects,tmp_path):
    library=projects('library');old=_capture_shape(library)
    library.call('entity.add',{'id':'other','kind':'sphere','params':{'radius':.2}})
    library.call('library.capture',{'id':'unrelated','entity_ids':['other'],'semantics':{'domain':'prop','roles':['decoration'],'state':'static'}})
    first,second,third=[projects(name) for name in ('first','second','unrelated-consumer')]
    instances=[]
    for i,service in enumerate((first,second)):
        instances.append(service.call('library.instantiate',{'source_project':str(library.store.project_dir),'id':old['id'],
            'prefix':'shared','offset':[2*i,3*i,0]}))
    third.call('library.instantiate',{'source_project':str(library.store.project_dir),'id':'unrelated','prefix':'kept'})
    unrelated_before=(third.store.project_dir/'project.json').read_bytes()
    prior={key:(library.store.project_dir/'asset_library'/old['id']/key).read_bytes() for key in ('source.json','record.json','closure.json')}
    old_projects=[service.store.snapshot() for service in (first,second)]
    successor=library.call('library.adapt',{'id':old['id'],'need':_need([.8,1.2,2.4]),
        'successor_id':'support-v2','promote_revision':True})['record']
    report=library.call('library.dependencies',{'id':old['id']})
    assert {x['project_id'] for x in report['affected']}=={first.store.source['id'],second.store.source['id']}
    assert {x['project_id'] for x in report['unaffected']}=={third.store.source['id']}
    for i,(service,instance) in enumerate(zip((first,second),instances)):
        before=service.store.snapshot();manifest=before['semantic_instances'][instance['instance_id']]['input_manifest']
        with pytest.raises(RevisionConflict):
            service.call('library.migrate',{'source_project':str(library.store.project_dir),'instance_id':instance['instance_id'],
                'to_id':successor['id'],'expected_revision':before['revision']-1})
        assert digest(service.store.snapshot())==digest(before)
        result=service.call('library.migrate',{'source_project':str(library.store.project_dir),'instance_id':instance['instance_id'],
            'expected_revision':before['revision']})
        assert result['status']=='completed' and result['old_version_retained'] and result['old_private_inputs_retained']
        assert result['adapter_execution']['project_id']==service.store.source['id']
        assert all(item['process_exit_code']==0 for item in result['adapter_execution']['executions'])
        assert all(item['passed'] for item in result['adapter_execution']['checks'])
        assert Path(manifest).is_file()
        assert np.allclose(_export_extents(service,tmp_path/('migrated-'+str(i)+'.glb')),[.8,1.2,2.4],atol=1e-6)
        assert service.store.source['semantic_instances'][instance['instance_id']]['migration']['source_hash']==digest(old_projects[i])
    assert (third.store.project_dir/'project.json').read_bytes()==unrelated_before
    assert not library.call('library.dependencies',{'id':old['id']})['affected']
    assert all((library.store.project_dir/'asset_library'/old['id']/key).read_bytes()==value for key,value in prior.items())
    assert first.store.source['semantic_instances'][instances[0]['instance_id']]['migration']['adapter_execution']['input_hash']!=second.store.source['semantic_instances'][instances[1]['instance_id']]['migration']['adapter_execution']['input_hash']


def test_private_edits_block_migration_before_source_commit(projects):
    library=projects('library');_capture_shape(library);consumer=projects('consumer')
    instance=consumer.call('library.instantiate',{'source_project':str(library.store.project_dir),'id':'support-v1','prefix':'mine'})
    library.call('library.adapt',{'id':'support-v1','need':_need([2,3,4]),'successor_id':'support-v2','promote_revision':True})
    consumer.call('entity.update',{'id':instance['entity_map']['support'],'patch':{'position':[8,2,1]}})
    before=(consumer.store.project_dir/'project.json').read_bytes()
    with pytest.raises(ValueError,match='Private instance changed'):
        consumer.call('library.migrate',{'source_project':str(library.store.project_dir),'instance_id':instance['instance_id']})
    assert (consumer.store.project_dir/'project.json').read_bytes()==before
    report=library.call('library.dependencies',{'id':'support-v1'})
    assert report['affected'][0]['status']=='private_changes_require_reprepare'


def test_generated_time_adapter_preserves_normalized_seek_and_independent_instances(projects):
    library=projects('motions')
    library.call('entity.add',{'id':'moving','kind':'box','params':{'size':[.1,.2,.3]}})
    library.call('timeline.key',{'target':'moving','property':'position','time':0,'value':[0,0,0]})
    library.call('timeline.key',{'target':'moving','property':'position','time':3,'value':[2,1,4]})
    source=library.store.snapshot();source['timeline']['duration']=3
    library.store.execute('source.replace',{'source':source},source['revision'])
    library.call('library.capture',{'id':'motion-v1','entity_ids':['moving'],
        'semantics':{'domain':'motion','roles':['path'],'clock':'seconds','state':'keyframed','replay':'seekable'}})
    consumers=[projects('motion-a'),projects('motion-b')];candidates=[]
    for service,duration in zip(consumers,(8.5,1.75)):
        need={'domain':'motion','roles':['path'],'clock':'seconds','state':'keyframed','replay':'seekable',
            'constraints':{'duration_s':duration}}
        result=service.call('library.resolve',{'source_project':str(library.store.project_dir),'need':need,'prefix':'time'})
        assert result['status']=='completed';record=result['adaptation']['record']
        candidates.append(record['adaptation']['producers'][0]['candidate_id'])
        for fraction in (0,.17,.5,.83,1):
            expected=evaluate_timeline(source,3*fraction)['entities'][0]['position']
            actual=evaluate_timeline(service.store.snapshot(),duration*fraction)['entities'][0]['position']
            assert np.allclose(actual,expected,rtol=1e-10,atol=1e-10)
    assert candidates[0]==candidates[1]
    consumers[0].call('timeline.key',{'target':'time-moving','property':'position','time':0,'value':[9,9,9]})
    assert evaluate_timeline(consumers[1].store.snapshot(),0)['entities'][0]['position']==[0,0,0]


def test_affine_adaptation_preserves_nonprimitive_uv_materials_and_nested_geometry(projects,tmp_path):
    library=projects('mesh-library')
    library.call('material.add',{'material':{'id':'blue','type':'principled','base_color':[.1,.2,.8],'roughness':.3}})
    library.call('entity.add',{'id':'base','kind':'box','params':{'size':[.6,1.3,.4]},'rotation':[0,0,31]})
    vertices=[[0,0,0],[1.1,0,0],[0,.7,0],[.2,.3,1.4]]
    faces=[[0,2,1],[0,1,3],[1,2,3],[2,0,3]];uv=[[0,0],[1,0],[0,1],[.4,.7]]
    library.call('entity.add',{'id':'shape','kind':'mesh','parent':'base','position':[.4,.2,.6],
        'material':'blue','params':{'source_mesh':{'vertices':vertices,'faces':faces,'uv':uv}}})
    library.call('library.capture',{'id':'assembly','entity_ids':['base'],
        'semantics':{'domain':'prop','roles':['assembly'],'state':'static'},'constraints':{'dimensions_m':[99,99,99]}})
    actual=library.call('library.query',{'need':{'domain':'prop','roles':['assembly'],'constraints':{'dimensions_m':[99,99,99]}}})
    assert not actual['eligible'], 'Authored dimension labels cannot override measured geometry'
    consumer=projects('mesh-consumer')
    result=consumer.call('library.resolve',{'source_project':str(library.store.project_dir),'prefix':'model',
        'need':{'domain':'prop','roles':['assembly'],'state':'static','constraints':{'dimensions_m':[2.2,3.3,1.7]}}})
    assert result['status']=='completed'
    entities={e['id']:e for e in consumer.store.source['entities']}
    assert entities['model-base']['material']=='model-default' and entities['model-shape']['material']=='model-blue'
    assert np.allclose(entities['model-shape']['params']['source_mesh']['uv'],uv,rtol=1e-6,atol=1e-6)
    assert np.array_equal(entities['model-shape']['params']['source_mesh']['faces'],faces)
    assert np.allclose(_export_extents(consumer,tmp_path/'assembly.glb'),[2.2,3.3,1.7],atol=1e-6)


def test_private_texture_bytes_cannot_be_overwritten_by_version_migration(projects):
    from PIL import Image
    library=projects('textured-library');texture=library.store.project_dir/'texture.png'
    Image.new('RGB',(3,3),(60,130,200)).save(texture)
    library.call('material.update',{'id':'default','patch':{'textures':{'base_color':str(texture)}}})
    _capture_shape(library);consumer=projects('textured-consumer')
    instance=consumer.call('library.instantiate',{'source_project':str(library.store.project_dir),'id':'support-v1','prefix':'mine'})
    library.call('library.adapt',{'id':'support-v1','need':_need([2,3,4]),'successor_id':'support-v2','promote_revision':True})
    copied=Path(consumer.store.source['materials']['mine-default']['textures']['base_color'])
    Image.new('RGB',(3,3),(210,10,70)).save(copied)
    accepted=(consumer.store.project_dir/'project.json').read_bytes();edited=copied.read_bytes()
    with pytest.raises(RuntimeError,match='Retained dependency was changed'):
        consumer.call('library.migrate',{'source_project':str(library.store.project_dir),'instance_id':instance['instance_id']})
    assert (consumer.store.project_dir/'project.json').read_bytes()==accepted and copied.read_bytes()==edited
