"""Admission age survives real task dispatch, body creation and native handoff."""
from imaginery.resource_pool import ResourcePool,resource_lineage
from imaginery.service import StudioService
from imaginery.store import ProjectStore


def test_missing_body_and_scoped_retry_keep_dependency_ready_admission_age(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'pool'))
    studio=StudioService(ProjectStore.create(tmp_path/'project'))
    try:
        task=studio.call('task.create',{'intent':'Compute a measurement with a missing implementation',
            'steps':[{'id':'measurement','operation':'measurement.double','args':{'x':7}}]})
        waiting=studio.call('task.run',{'task_id':task['id']})
        assert waiting['status']=='WAIT_HOST_PULL'
        original=waiting['items']['measurement']['resource_lineage']
        studio.call('factory.build',{'spec':{'id':'measurement.double'},
            'code':'def run(d):\n    return 2*d["x"]\n',
            'qualification_cases':[{'input':{'x':2},'checks':[{'equals':4}]},
                                   {'input':{'x':-3},'checks':[{'equals':-6}]}]})
        done=studio.call('task.run',{'task_id':task['id']})
        assert done['status']=='completed' and done['results']['measurement']['output']==14
        admitted=done['results']['measurement']['receipt']['resource_admission']
        assert admitted['lineage_id']==original['lineage_id']
        assert admitted['lineage_age_sequence']==original['age_sequence']
        studio.call('task.retry',{'task_id':task['id'],'step_id':'measurement','args':{'x':11}})
        repaired=studio.call('task.run',{'task_id':task['id'],'resume':True})
        assert repaired['status']=='completed' and repaired['results']['measurement']['output']==22
        assert len(repaired['items']['measurement']['attempts'])==2
        second=repaired['results']['measurement']['receipt']['resource_admission']
        assert second['lineage_id']==admitted['lineage_id']
        assert second['lineage_age_sequence']==admitted['lineage_age_sequence']
        separate=studio.call('factory.invoke',{'provider_id':'measurement.double','input':{'x':13}})
        assert separate['output']==26
        direct=separate['receipt']['resource_admission']
        assert direct['lineage_id']!=original['lineage_id']
        assert direct['lineage_age_sequence']>original['age_sequence']
        assert not ResourcePool().status()['leases']
    finally:studio.manager.close()


def test_native_detached_job_inherits_pool_issued_age_across_process_handoff(tmp_path,monkeypatch):
    monkeypatch.setenv('IMAGINERY_RESOURCE_STATE',str(tmp_path/'pool'))
    studio=StudioService(ProjectStore.create(tmp_path/'native-project'))
    pool=ResourcePool();parent=pool.new_lineage('native-test-goal','ready-render')
    try:
        with resource_lineage(parent):
            jid=studio.manager.submit(studio.store.snapshot(),studio.store.project_dir,
                {'backend':'mitsuba','device':'cpu','width':40,'height':32,'spp':2},detached=True)
        result=studio.manager.wait(jid,timeout=120)
        assert result['status']=='completed',result.get('error')
        assert result['resources_retired']
        child=result['resource_lineage'];admitted=result['resource_admission']
        assert child['lineage_id']!=parent['lineage_id']
        assert child['root_lineage']==parent['lineage_id']
        assert child['age_sequence']==parent['age_sequence']
        assert admitted['lineage_id']==child['lineage_id']
        assert admitted['lineage_age_sequence']==parent['age_sequence']
        assert not pool.status()['leases']
    finally:studio.manager.close()
