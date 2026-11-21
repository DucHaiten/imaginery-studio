"""Real native EXR, persisted owners and decoded recording regressions."""
import json
from pathlib import Path
import time

import numpy as np
import pytest

from imaginery.convergence import ConvergenceRunner, radiance_metrics
from imaginery.jobs import RenderManager, project_native_slot
from imaginery.recording import RecordingSession
from imaginery.store import ProjectStore


def make_project(path, geometry=False):
    store=ProjectStore.create(path,'v0.5 native convergence and capture')
    store.execute('render.set',{'patch':{'width':24,'height':16,'spp':1,'denoise':False,'backend':'mitsuba','device':'cpu','max_depth':4,'aov':False}})
    if geometry:
        store.execute('entity.add',{'entity':{'id':'sphere','kind':'sphere','material':'default','params':{'radius':1},'position':[0,0,1]}})
        store.execute('camera.set',{'patch':{'position':[0,-4,1.5],'target':[0,0,1]}})
    return store


def test_native_independent_seed_convergence_and_pixel_verification(tmp_path):
    store=make_project(tmp_path)
    manager=RenderManager(tmp_path)
    runner=ConvergenceRunner(store,manager)
    try:
        result=runner.run({'initial_spp':1,'max_spp':4,'thresholds':{'relative_rmse':.00001,'p95_absolute_error':.00001},
                           'regions':[{'id':'left','rect':[0,0,12,16]},{'id':'right','rect':[12,0,12,16]}]})
        assert result['status']=='converged',result
        assert len(result['stages'])==3
        assert result['pixel_samples_spent']==2*4*24*16
        assert [stage['samples'][0]['batch_spp'] for stage in result['stages']]==[1,1,2]
        assert all(not sample.get('denoise',False) for stage in result['stages'] for sample in stage['samples'])
        verified=runner.verify(result['id'])
        assert verified['status']=='PASS',verified
        assert Path(result['output']['linear_exr']).is_file()
        # Stored predicates alone are not evidence: retained radiance must match.
        sample=result['stages'][0]['samples'][0]
        path=Path(sample['linear_exr']);original=path.read_bytes();path.write_bytes(original+b'changed')
        with pytest.raises(ValueError,match='bytes changed'):
            runner.verify(result['id'])
        path.write_bytes(original)
        store.execute('environment.set',{'patch':{'strength':.7}})
        assert runner.verify(result['id'])['reason']=='stale_source'
    finally:
        manager.close()


def test_native_noise_exhausts_budget_without_faking_acceptance(tmp_path):
    store=make_project(tmp_path,geometry=True)
    manager=RenderManager(tmp_path)
    try:
        runner=ConvergenceRunner(store,manager)
        result=runner.run({'initial_spp':1,'max_spp':2,'thresholds':{'relative_rmse':.00000001,'p95_absolute_error':.00000001}})
        assert result['status']=='budget_exhausted',result
        assert result['thresholds_met'] is False
        assert runner.verify(result['id'])['passed'] is False
    finally: manager.close()


def test_convergence_owner_cancellation_and_resume_native(tmp_path):
    store=make_project(tmp_path)
    runner=ConvergenceRunner(store)
    with project_native_slot(tmp_path):
        started=runner.start({'initial_spp':1,'max_spp':4},wait=False)
        assert started['owner_pid']
        runner.cancel(started['id'])
    deadline=time.monotonic()+30
    while runner.status(started['id'])['status'] not in {'cancelled','failed','converged'} and time.monotonic()<deadline:
        time.sleep(.05)
    cancelled=runner.status(started['id'])
    assert cancelled['status']=='cancelled',cancelled
    resumed=runner.resume(started['id'],wait=True)
    assert resumed['status']=='converged' and resumed['attempt']==2,resumed


def test_region_measurements_see_local_errors():
    a=np.ones((12,12,3));b=a.copy();b[4:8,4:8]+=1
    mask=np.zeros((12,12),dtype=bool);mask[4:8,4:8]=True
    result=radiance_metrics(a,b,mask)
    assert result['pixel_count']==16 and result['rmse']==1
    assert radiance_metrics(a,b,~mask)['rmse']==0


@pytest.mark.parametrize('backend,calibrated',[('mitsuba',False),('mitsuba',True),('luxcore',False)])
def test_native_rgba_coverage_preserves_black_geometry_and_aov_layout(tmp_path,backend,calibrated,record_property):
    from PIL import Image
    import mitsuba as mi
    from imaginery.renderer import AOV_CHANNELS,display_transform
    store=make_project(tmp_path,geometry=True)
    store.execute('material.add',{'material':{'id':'black','type':'diffuse','base_color':[0,0,0]}})
    store.execute('entity.update',{'id':'sphere','patch':{'material':'black'}})
    if calibrated:
        store.execute('camera.set',{'patch':{'projection':'orthographic','fx':12,'fy':12,'cx':15.5,'cy':11.5,
            'world_to_camera':[[1,0,0,0],[0,0,-1,1],[0,1,0,4],[0,0,0,1]]}})
    manager=RenderManager(tmp_path)
    try:
        job=manager.wait(manager.submit(store.snapshot(),tmp_path,{'backend':backend,'device':'cpu','width':32,'height':24,
            'spp':32,'batch_spp':8,'tile_size':16,'aov':True,'transparent_background':True}),timeout=60)
        assert job['status']=='completed',job
        result=job['result'];rgba=np.asarray(Image.open(result['paths']['png']))
        alpha=np.asarray(mi.Bitmap(result['paths']['alpha_exr'])).reshape(24,32)
        raw=np.asarray(mi.Bitmap(result['paths']['linear_exr']))
        aov=np.asarray(mi.Bitmap(result['paths']['aov_exr']))
        assert rgba.shape==(24,32,4) and aov.shape==(24,32,len(AOV_CHANNELS))
        if backend=='luxcore':
            from test_luxcore_alpha_v050 import verify_native_alpha_files
            record_property('native_alpha_verification',verify_native_alpha_files(alpha,rgba,
                result['paths']['native_alpha_exr'],result['paths']['alpha_exr']))
        else:
            assert alpha.min()==0 and alpha.max()==1 and np.any((alpha>0)&(alpha<1))
        assert np.array_equal(rgba[:,:,3],np.uint8(np.rint(alpha*255)))
        assert np.max(raw)<.000001 and np.max(rgba[:,:,:3])==0
        assert np.any((alpha>.99)&(aov[:,:,3]>0))
        assert result['aov']['channels']==AOV_CHANNELS
        assert result['alpha']['background_inferred_from_rgb'] is False
        # A bright material proves edge colour is unpremultiplied in linear space.
        store.execute('entity.update',{'id':'sphere','patch':{'material':'default'}})
        bright=manager.wait(manager.submit(store.snapshot(),tmp_path,{'backend':backend,'device':'cpu','width':32,'height':24,
            'spp':32,'batch_spp':8,'tile_size':16,'aov':False,'transparent_background':True}),timeout=60)
        assert bright['status']=='completed',bright
        paths=bright['result']['paths'];rgb=np.asarray(mi.Bitmap(paths['linear_exr']));coverage=np.asarray(mi.Bitmap(paths['alpha_exr'])).reshape(24,32)
        straight=np.divide(rgb,coverage[...,None],out=np.zeros_like(rgb),where=coverage[...,None]>0)
        pixels=np.asarray(Image.open(paths['png']))
        assert np.array_equal(pixels[:,:,:3],display_transform(straight,bright['result']['camera'],bright['result']['settings']['seed']))
    finally:manager.close()


def test_actual_service_session_records_native_output_and_decodes(tmp_path):
    store=make_project(tmp_path,geometry=True)
    manager=RenderManager(tmp_path)
    recording=RecordingSession(store);recording.attach_manager(manager)
    try:
        started=recording.start({'fps':4,'width':480,'height':320,'max_gap_seconds':5})
        token=recording.begin_operation('entity.update',{'id':'sphere','patch':{'position':[.2,0,1]}})
        result=store.execute('entity.update',{'id':'sphere','patch':{'position':[.2,0,1]}})
        recording.end_operation(token,result)
        token=recording.begin_operation('render.start',{'wait':True})
        job=manager.wait(manager.submit(store.snapshot(),tmp_path),timeout=60)
        recording.end_operation(token,{'job_id':job['id'],'status':job['status']})
        assert job['status']=='completed',job
        time.sleep(.3)
        stopped=recording.stop(timeout=30)
        assert stopped['status']=='completed',stopped
        assert stopped['media']['validation']['decoded_frames']>0
        assert any(c['provenance'].get('native_frame') for c in stopped['captures'])
        verified=recording.verify(started['id'],required_source_id=store.source['id'],minimum_revision=store.source['revision'])
        assert verified['status']=='PASS',verified
        assert verified['revision_range'][1]==store.source['revision']
        path=Path(stopped['captures'][0]['path']);path.write_bytes(path.read_bytes()+b'tamper')
        with pytest.raises(ValueError,match='capture pixels'):
            recording.verify(started['id'])
    finally:
        manager.close()
        active=recording.status()
        if active.get('status')=='recording': recording.stop()


def test_recording_cannot_retroactively_claim_earlier_task(tmp_path):
    store=make_project(tmp_path)
    session=RecordingSession(store)
    started=session.start({'fps':4,'width':320,'height':240,'requested_start':time.time()-20})
    time.sleep(.4)
    result=session.stop(timeout=30)
    assert result['status']=='partial'
    assert any(gap['reason']=='capture started after the requested interval' for gap in result['gaps'])
    assert session.verify(started['id'])['passed'] is False


def test_qt_provider_records_actual_widget_pixels(tmp_path):
    from PySide6.QtWidgets import QApplication,QLabel
    app=QApplication.instance() or QApplication([])
    widget=QLabel('Source revision A');widget.resize(320,240);widget.show();app.processEvents()
    session=RecordingSession(make_project(tmp_path));session.attach_widget(widget)
    started=session.start({'provider':'qt_widget','fps':5,'width':320,'height':240})
    widget.setText('Source revision B')
    deadline=time.monotonic()+.3
    while time.monotonic()<deadline:
        app.processEvents();time.sleep(.01)
    stopped=session.stop(timeout=30)
    assert stopped['status']=='completed',stopped
    assert len({c['sha256'] for c in stopped['captures']})>=2
    assert all(c['provenance']['kind']=='qt_widget' for c in stopped['captures'])
    assert session.verify(started['id'],required_provider='qt_widget')['status']=='PASS'
    widget.close();app.processEvents()


def test_native_hair_absorption_texture_affects_actual_radiance(tmp_path):
    from imaginery.convergence import _read_rgb
    from imaginery.renderer import _runtime
    mi,_=_runtime()
    store=make_project(tmp_path)
    store.execute('camera.set',{'patch':{'position':[0,-3,1.2],'target':[0,0,1.2],'fov':35}})
    curve=tmp_path/'fibers.curves'
    curve.write_text('\n\n'.join('\n'.join(f'{x} 0 {z} .025' for z in [.7,.9,1.5,1.7]) for x in [-.3,-.2,-.1,0,.1,.2,.3])+'\n')
    low=tmp_path/'low.exr';high=tmp_path/'high.exr'
    mi.Bitmap(np.tile(np.array([.2,.4,.8],np.float32),(4,4,1))).write(str(low))
    mi.Bitmap(np.tile(np.array([20,40,80],np.float32),(4,4,1))).write(str(high))
    store.execute('material.add',{'material':{'id':'hair','type':'hair','roughness':.3,'textures':{'sigma_a':{'path':'low.exr','color_space':'linear'}}}})
    store.execute('entity.add',{'entity':{'id':'fibers','kind':'curves','geometry':{'path':'fibers.curves'},'material':'hair'}})
    manager=RenderManager(tmp_path)
    try:
        first=manager.wait(manager.submit(store.snapshot(),tmp_path,{'width':32,'height':32,'spp':8}),timeout=30)
        assert first['status']=='completed',first
        store.execute('material.update',{'id':'hair','patch':{'textures':{'sigma_a':{'path':'high.exr','color_space':'linear'}}}})
        second=manager.wait(manager.submit(store.snapshot(),tmp_path,{'width':32,'height':32,'spp':8}),timeout=30)
        assert second['status']=='completed',second
        assert second['result']['scene_audit']['materials']['hair']['hair_absorption_mapping']['working_units']=='inverse metres'
        assert np.max(np.abs(_read_rgb(first['result']['paths']['linear_exr'])-_read_rgb(second['result']['paths']['linear_exr'])))>.001
    finally:manager.close()
