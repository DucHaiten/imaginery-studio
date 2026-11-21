"""Real process/native regressions for retained jobs and shared control."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import queue
import threading

import pytest

from imaginery.devices import DeviceError, select_backend
from imaginery.jobs import RenderManager, project_native_slot, owner_alive
from imaginery.provenance import verify_retained
from imaginery.store import ProjectStore


def project(tmp_path):
    store=ProjectStore.create(tmp_path,'Job upgrade native smoke')
    store.execute('render.set',{'patch':{'width':32,'height':24,'spp':1,'denoise':False,'backend':'mitsuba','device':'cpu','max_depth':4}})
    store.execute('entity.add',{'entity':{'id':'ball','name':'Ball','kind':'sphere','material':'default','params':{'radius':.5},'position':[0,0,.5]}})
    return store


def cli(project_path,*args):
    env=dict(os.environ);env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'app')
    result=subprocess.run([sys.executable,'-m','imaginery.cli','--project',str(project_path),*args],
                          capture_output=True,text=True,env=env,timeout=120)
    assert result.returncode==0,(result.stdout,result.stderr)
    return json.loads(result.stdout)


def test_render_playhead_request_preserves_source_basis_and_resume_pose(tmp_path):
    store=project(tmp_path)
    store.execute('timeline.key',{'target':'ball','property':'position','time':0,'value':[0,0,.5]})
    store.execute('timeline.key',{'target':'ball','property':'position','time':1,'value':[.5,0,.5]})
    before=store.snapshot();manager=RenderManager(tmp_path)
    try:
        jid=manager.submit(before,tmp_path,timeline_override={'time':1,'evaluate':True})
        result=manager.wait(jid,timeout=60)
        assert result['status']=='completed' and result['is_current'],result
        retained=json.loads(Path(result['output_dir'],'snapshot.json').read_text())
        assert retained['timeline']['time']==1 and retained['timeline']['evaluate'] is True
        assert next(e for e in retained['entities'] if e['id']=='ball')['position']==[.5,0,.5]
        assert ProjectStore.open(tmp_path).snapshot()==before
        resumed=manager.wait(manager.resume(jid,detached=False),timeout=60)
        assert resumed['status']=='completed'
        pose=json.loads(Path(resumed['output_dir'],'snapshot.json').read_text())
        assert pose['timeline']['time']==1 and pose['timeline']['evaluate'] is True
        store.execute('entity.update',{'id':'ball','patch':{'position':[1,0,.5]}})
        assert manager.status(jid)['status']=='completed_stale'
    finally:manager.close()


def test_cli_preset_and_explicit_override_use_real_native_render(tmp_path):
    store=project(tmp_path)
    store.execute('render.set',{'patch':{'denoise':True}})
    result=cli(tmp_path,'render')
    assert result['status']=='completed',result
    actual=result['result']['settings']
    assert [actual[k] for k in ['width','height','spp','denoise']]==[32,24,1,True]
    override=cli(tmp_path,'render','--width','40','--spp','2','--no-denoise')
    assert [override['result']['settings'][k] for k in ['width','height','spp','denoise']]==[40,24,2,False]
    assert Path(override['output_dir'],'frame.png').is_file()


def test_detached_cli_owner_survives_exit_and_cross_process_cancel(tmp_path):
    project(tmp_path)
    manager=RenderManager(tmp_path)
    try:
        with project_native_slot(tmp_path):
            job=cli(tmp_path,'command','render.start','--args',json.dumps({'wait':False}))
            assert job['owner_pid']!=os.getpid() and owner_alive(job) is True
            # The requesting CLI has exited; another real CLI can discover and cancel.
            status=cli(tmp_path,'command','render.status','--args',json.dumps({'job_id':job['id']}))
            assert status['status']=='queued' and status['owner_alive'] is True
            cancelled=cli(tmp_path,'command','render.cancel','--args',json.dumps({'job_id':job['id']}))
            assert cancelled['cancel_requested']
        assert manager.wait(job['id'],timeout=30)['status']=='cancelled'
        resumed=cli(tmp_path,'command','render.resume','--args',json.dumps({'job_id':job['id'],'wait':True}))
        assert resumed['id']!=job['id'] and resumed['status']=='completed',resumed
        assert Path(resumed['output_dir'],'frame.png').is_file()
    finally:manager.close()


def test_retained_queued_assets_native_result_and_external_stale(tmp_path):
    store=project(tmp_path)
    ply=tmp_path/'triangle.ply'
    ply.write_text('ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\nend_header\n-1 0 0\n1 0 0\n0 0 1\n3 0 1 2\n')
    store.execute('entity.add',{'entity':{'id':'triangle','kind':'mesh','material':'default','geometry':{'path':'triangle.ply'}}})
    original=ply.read_bytes();revision=store.source['revision'];manager=RenderManager(tmp_path)
    try:
        with project_native_slot(tmp_path):
            jid=manager.submit(store.snapshot(),tmp_path,detached=True)
            captured=manager.status(jid)
            original_record=next(x for x in captured['input_basis']['assets'] if x['path']==str(ply))
            assert original_record['sha256']==hashlib.sha256(original).hexdigest()
            ply.write_bytes(original.replace(b'0 0 1',b'0 0 2'))
            assert store.source['revision']==revision  # Disk bytes alone invalidate the result.
        result=manager.wait(jid,timeout=120)
        assert result['status']=='completed_stale' and result['is_current'] is False,result
        assert result['requested_revision']==result['actual_source_revision']==result['result']['revision']==revision
        verify_retained(result['retained_source_manifest']);verify_retained(result['retained_compiled_manifest'])
        assert Path(result['output_dir'],'frame.png').is_file()
        for name,expected in result['output_artifacts'].items():
            assert hashlib.sha256(Path(result['output_dir'],name).read_bytes()).hexdigest()==expected
        assert set(result['output_artifacts'])=={'frame.png','frame.json','snapshot.json'}
        another=RenderManager(tmp_path)
        try:assert another.status(jid)['status']=='completed_stale'
        finally:another.close()
    finally:manager.close()


def test_completed_status_rechecks_current_project_after_external_commit(tmp_path):
    store=project(tmp_path);manager=RenderManager(tmp_path)
    try:
        result=manager.wait(manager.submit(store.snapshot(),tmp_path),timeout=120)
        assert result['status']=='completed',result
        external=ProjectStore.open(tmp_path);external.execute('camera.set',{'patch':{'position':[4,-5,2]}})
        assert manager.status(result['id'])['status']=='completed_stale'
        assert manager.status(result['id'])['is_current'] is False
    finally:manager.close()


def test_auto_device_filters_scene_features_before_hardware_rank():
    inventory=[{'backend':'luxcore','device_type':'opencl','device_index':0},
               {'backend':'mitsuba','device_type':'cpu','device_index':None}]
    source={'materials':{'strand':{'type':'hair'}},'entities':[{'material':'strand','kind':'curves'}], 'render':{'max_depth':-1}}
    selection=select_backend({},devices=inventory,source=source)
    assert (selection['backend'],selection['device_type'])==('mitsuba','cpu')
    assert set(selection['required_features'])=={'pigment_hair_bsdf','unlimited_path_depth'}
    with pytest.raises(DeviceError) as error:select_backend({'device':'opencl:0'},devices=inventory,source=source)
    assert set(error.value.requirements)=={'pigment_hair_bsdf','unlimited_path_depth'}
    finite={'render':{'max_depth':8},'materials':{},'entities':[]}
    assert select_backend({},devices=inventory,source=finite)['backend']=='luxcore'


def test_wrong_owner_creation_identity_is_not_treated_as_live(tmp_path):
    assert owner_alive({'owner_pid':os.getpid(),'owner_identity':'not-this-process-creation'}) is False


def test_device_requirements_match_active_parts_and_inherited_visibility():
    inventory=[{'backend':'luxcore','device_type':'opencl','device_index':0},
               {'backend':'mitsuba','device_type':'cpu','device_index':None}]
    source={'render':{'max_depth':4},'materials':{'hair':{'type':'hair'},'plain':{'type':'diffuse'}},
            'entities':[{'id':'parent','visible':True},
                        {'id':'child','parent':'parent','material':'plain','geometry':{
                            'path':'active.ply','render_parts':False,
                            'parts':[{'path':'unused.serialized','material':'hair'}]}}]}
    assert select_backend({},devices=inventory,source=source)['backend']=='luxcore'
    source['entities'][1]['geometry']['render_parts']=True
    active=select_backend({},devices=inventory,source=source)
    assert active['backend']=='mitsuba'
    assert set(active['required_features'])=={'pigment_hair_bsdf','mitsuba_serialized_geometry'}
    source['entities'][0]['visible']=False
    assert select_backend({},devices=inventory,source=source)['backend']=='luxcore'


@pytest.mark.parametrize('wrapping,backend',[('mirror','mitsuba'),('black','luxcore'),('white','luxcore')])
def test_device_texture_wrapping_contract_is_backend_specific(wrapping,backend):
    inventory=[{'backend':'mitsuba','device_type':'cuda','device_index':0},
               {'backend':'luxcore','device_type':'opencl','device_index':0}]
    source={'render':{'max_depth':4},'materials':{'m':{'type':'diffuse','textures':{'base_color':{'path':'texture.png','wrap':wrapping}}}},
            'entities':[{'id':'ball','kind':'sphere','material':'m'}]}
    selected=select_backend({},devices=inventory,source=source)
    assert selected['backend']==backend and selected['required_features']==['texture_wrap_'+wrapping]


def test_actual_mcp_video_session_can_status_cancel_and_complete(tmp_path):
    project(tmp_path);messages=queue.Queue();counter=0
    env=dict(os.environ);env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'app')
    log=(tmp_path/'mcp-stderr.log').open('w')
    child=subprocess.Popen([sys.executable,'-m','imaginery.cli','--project',str(tmp_path),'serve-mcp'],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,bufsize=1,env=env)
    def read():
        for line in child.stdout:
            try:messages.put(json.loads(line))
            except ValueError:continue
    threading.Thread(target=read,daemon=True).start()
    def rpc(method,params):
        nonlocal counter
        counter+=1;child.stdin.write(json.dumps({'jsonrpc':'2.0','id':counter,'method':method,'params':params})+'\n');child.stdin.flush()
        response=messages.get(timeout=30)
        assert response['id']==counter and 'error' not in response,response
        return response['result']
    def tool(name,args):
        response=rpc('tools/call',{'name':name,'arguments':args})
        assert not response.get('isError'),response
        return json.loads(response['content'][0]['text'])
    options={'width':32,'height':24,'spp':1,'fps':2,'duration':1,'reconstruction':'off','warmup_frames':0}
    try:
        rpc('initialize',{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'job-upgrade-regression','version':'1'}})
        child.stdin.write(json.dumps({'jsonrpc':'2.0','method':'notifications/initialized'})+'\n');child.stdin.flush()
        with project_native_slot(tmp_path):
            job=tool('export_video',{'path':str(tmp_path/'cancelled.mp4'),'settings':options,'wait':False})
            status=tool('render_status',{'job_id':job['id']})
            assert status['status']=='queued' and status['owner_alive'] is True
            assert any(x['id']==job['id'] for x in tool('render_list',{}))
            assert tool('render_cancel',{'job_id':job['id']})['cancel_requested']
        deadline=time.monotonic()+30
        while tool('render_status',{'job_id':job['id']})['status']!='cancelled':
            assert time.monotonic()<deadline;time.sleep(.05)
        actual=tool('export_video',{'path':str(tmp_path/'actual.mp4'),'settings':options,'wait':False})
        deadline=time.monotonic()+120
        while True:
            status=tool('render_status',{'job_id':actual['id']})
            if status['status'] in {'completed','completed_stale','failed','validation_failed','interrupted','candidate'}:break
            assert time.monotonic()<deadline;time.sleep(.05)
        assert status['status']=='completed',status
        assert status['resources_retired'] and status['result']['media_validation']['decoded_frames']==2
        assert (tmp_path/'actual.mp4').is_file() and child.poll() is None
    finally:
        child.stdin.close()
        try:child.wait(timeout=15)
        except subprocess.TimeoutExpired:child.terminate();child.wait(timeout=10)
        child.stdout.close();log.close()


def test_ui_inspector_stale_edit_is_rejected(tmp_path,monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from imaginery.ui import StudioWindow
    app=QApplication.instance() or QApplication([])
    store=project(tmp_path)
    monkeypatch.setattr(StudioWindow,'refresh_devices',lambda self:None)
    window=StudioWindow(store,auto_render=False)
    try:
        window._selected_id='ball';window._selected_kind='entity';window._sync()
        base=store.source['revision'];window.entity_vectors['position'][0].setValue(.2)
        other=ProjectStore.open(tmp_path);other.execute('entity.update',{'id':'ball','patch':{'name':'External change'}})
        store.refresh();window._sync()
        assert window._inspector_base_revision==base
        result=window.command('entity.update',{'id':'ball','patch':{'name':'Stale editor'}})
        assert result['ok'] is False
        assert ProjectStore.open(tmp_path).entity('ball')['name']=='External change'
    finally:window.shutdown();window.deleteLater();app.processEvents()


def test_async_video_candidate_preserves_previous_accepted_media_and_sidecar(tmp_path):
    store=project(tmp_path);manager=RenderManager(tmp_path);output=tmp_path/'publication.mp4'
    options={'width':32,'height':24,'spp':1,'fps':2,'duration':1,'reconstruction':'off','warmup_frames':0}
    try:
        first=manager.wait(manager.submit_export(store.snapshot(),tmp_path,output,options),timeout=120)
        assert first['status']=='completed',first
        prior_video=output.read_bytes();prior_sidecar=output.with_suffix('.json').read_bytes()
        store.execute('workflow.configure',{'goal':{'intent':'A required appearance criterion remains unmeasured'},
            'criteria':[{'id':'test.reference_fidelity','kind':'likeness','required':True}]})
        second=manager.wait(manager.submit_export(store.snapshot(),tmp_path,output,{**options,'restart':True}),timeout=120)
        assert second['status']=='candidate' and second['goal_status']=='candidate',second
        assert second['result']['status']==second['result']['media_status']=='completed'
        assert second['acceptance']['status']=='incomplete'
        candidate=Path(second['result']['output_path'])
        assert candidate!=output and candidate.is_file() and Path(second['receipt_path']).is_file()
        assert output.read_bytes()==prior_video and output.with_suffix('.json').read_bytes()==prior_sidecar
    finally:manager.close()


def test_ui_queued_glb_rejects_source_changed_before_admission(tmp_path,monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from imaginery.ui import StudioWindow
    app=QApplication.instance() or QApplication([])
    store=project(tmp_path)
    monkeypatch.setattr(StudioWindow,'refresh_devices',lambda self:None)
    window=StudioWindow(store,auto_render=False);output=tmp_path/'queued.glb'
    try:
        window.manager.render_lock.acquire()
        try:
            jid=window.start_export('export.glb',{'path':str(output)})
            requested=window.export_jobs[jid]['requested_revision']
            external=ProjectStore.open(tmp_path)
            external.execute('entity.update',{'id':'ball','patch':{'name':'Changed while queued'}})
        finally:window.manager.render_lock.release()
        deadline=time.monotonic()+10
        while window.export_jobs[jid]['status']=='queued':
            app.processEvents();time.sleep(.01)
            assert time.monotonic()<deadline
        result=window.export_jobs[jid]
        assert result['status']=='failed' and 'Queued export source changed' in result['error'],result
        assert result['requested_revision']==requested
        assert not output.exists()
    finally:window.shutdown();window.deleteLater();app.processEvents()
