"""Recover actual native parameters and verify independent views and lifecycle."""
import copy
from pathlib import Path
import time

import numpy as np
import pytest

from imaginery.inverse_material import MaterialFitter
from imaginery.jobs import RenderManager, project_native_slot
from imaginery.reconstruction import camera_model, camera_rays
from test_render_execution_v050 import make_project


def native_targets(store, manager, *, calibrated=False):
    views=[]
    for index,(role,position) in enumerate([('fit',[0,-4,1.4]),('heldout',[3,-4,1.8])]):
        camera={**store.source['camera'],'position':position,'target':[0,0,1],'fov':45}
        if calibrated:
            camera=camera_model({**camera,'width':24,'height':16,'fx':22,'fy':19,'cx':10.3,'cy':7.8,
                                 'distortion_coefficients':[.03,-.01,.002,-.001,0]})
        job=manager.wait(manager.submit(store.snapshot(),store.project_dir,{'spp':16,'seed':17+index},camera_override=camera),timeout=30)
        assert job['status']=='completed',job
        views.append({'id':role,'role':role,'camera':camera,'image':job['result']['paths']['linear_exr'],'color_space':'linear','seed':17+index})
    return views


def test_calibrated_native_sensor_generates_the_reference_rays():
    from imaginery.renderer import _runtime,_camera_sensor
    mi,dr=_runtime()
    for projection in ['perspective','orthographic']:
        spec={'position':[.3,-4,1.8],'target':[0,0,1],'width':32,'height':24,
              'fx':31,'fy':28,'cx':12.1,'cy':7.2,'projection':projection}
        if projection=='perspective':spec['distortion_coefficients']=[.03,-.01,.002,-.001,0]
        camera=camera_model(spec);sensor=_camera_sensor(camera,{'width':32,'height':24,'spp':4})
        pixels=np.array([[0,0],[12,8],[31,23],[5,19]],dtype=float)
        origin,direction=camera_rays(pixels,camera)
        for point,o,d in zip(pixels,origin,direction):
            ray,_=sensor.sample_ray(0,0,mi.Point2f((point+.5)/[32,24]),mi.Point2f(.5,.5))
            assert np.allclose(np.asarray(ray.d).ravel(),d,atol=.000001)
            assert np.linalg.norm(np.asarray(ray.o).ravel()-o)<.000003


def test_native_fit_recovers_rgb_material_and_validates_calibrated_heldout(tmp_path):
    store=make_project(tmp_path,geometry=True)
    store.execute('material.update',{'id':'default','patch':{'type':'diffuse','base_color':[.35,.55,.7]}})
    manager=RenderManager(tmp_path)
    try:
        views=native_targets(store,manager,calibrated=True)
        store.execute('material.update',{'id':'default','patch':{'base_color':[.65,.2,.2]}})
        original=store.snapshot();runner=MaterialFitter(store,manager)
        fit=runner.run({'views':views,'parameters':[{'target':'material:default','property':'base_color','bounds':[.01,.99]}],
                        'settings':{'spp':16},'max_rmse':.001,'max_evaluations':30,'max_renders':40})
        assert fit['status']=='converged',fit
        assert np.allclose(fit['best_parameters'],[.35,.55,.7],atol=.002),fit['best_parameters']
        assert fit['heldout_checked'] and fit['identifiability']['rank']==3
        assert fit['relative_training_improvement']>.99
        proposal=runner.proposal(fit['id'])
        assert proposal['entities']==original['entities'] and proposal['camera']==original['camera']
        assert store.snapshot()==original
        assert runner.verify(fit['id'])['passed']
        path=Path(fit['final'][0]['receipt']['linear_exr']);path.write_bytes(path.read_bytes()+b'changed')
        with pytest.raises(ValueError,match='bytes changed'):runner.verify(fit['id'])
    finally:manager.close()


def test_native_fit_recovers_point_light_power(tmp_path):
    store=make_project(tmp_path,geometry=True)
    store.execute('material.update',{'id':'default','patch':{'type':'diffuse','base_color':[.5,.5,.5]}})
    store.execute('environment.set',{'patch':{'strength':0}})
    store.execute('light.add',{'light':{'id':'key','type':'point','position':[1,-2,4],'intensity':50,'color':[1,1,1]}})
    manager=RenderManager(tmp_path)
    try:
        views=native_targets(store,manager)
        store.execute('light.update',{'id':'key','patch':{'intensity':10}})
        runner=MaterialFitter(store,manager)
        fit=runner.run({'views':views,'parameters':[{'target':'light:key','property':'intensity','bounds':[1,100]}],
                        'settings':{'spp':16},'max_rmse':.001,'max_evaluations':20,'max_renders':30})
        assert fit['status']=='converged',fit
        assert abs(fit['best_parameters'][0]-50)<.1
        assert runner.verify(fit['id'])['passed']
    finally:manager.close()


def test_fit_budget_resume_reuses_native_evidence_and_cancellation(tmp_path):
    store=make_project(tmp_path,geometry=True)
    store.execute('material.update',{'id':'default','patch':{'type':'diffuse','base_color':[.4,.5,.6]}})
    manager=RenderManager(tmp_path)
    try:
        views=native_targets(store,manager)
        store.execute('material.update',{'id':'default','patch':{'base_color':[.2,.2,.2]}})
        runner=MaterialFitter(store,manager)
        fit=runner.run({'views':views,'parameters':[{'target':'material:default','property':'base_color','bounds':[.01,.99]}],
                        'settings':{'spp':16},'max_evaluations':2,'max_rmse':.001})
        assert fit['status']=='budget_exhausted' and not fit['passed']
        old=copy.deepcopy(fit['evaluations'])
        resumed=runner.resume(fit['id'],wait=True,max_evaluations=30)
        assert resumed['status']=='converged',resumed
        assert resumed['evaluations'][:len(old)]==old
        assert runner.verify(fit['id'])['passed']
        with project_native_slot(tmp_path):
            detached=runner.start({'views':views,'parameters':[{'target':'material:default','property':'base_color','bounds':[.01,.99]}],
                                   'settings':{'spp':16}})
            runner.cancel(detached['id'])
        deadline=time.monotonic()+30
        while runner.status(detached['id'])['status'] not in {'cancelled','failed'} and time.monotonic()<deadline:time.sleep(.05)
        assert runner.status(detached['id'])['status']=='cancelled'
    finally:manager.close()


def test_heldout_mismatch_and_material_light_ambiguity_do_not_pass(tmp_path):
    store=make_project(tmp_path,geometry=True)
    store.execute('material.update',{'id':'default','patch':{'type':'diffuse','base_color':[.4,.4,.4]}})
    manager=RenderManager(tmp_path)
    try:
        views=native_targets(store,manager)
        # Crop to pixels wholly on the Lambertian sphere, removing the known
        # background illumination that would otherwise resolve the scale gauge.
        mask=np.zeros((16,24),bool);mask[7:9,11:13]=True
        for view in views:view['mask']=mask.tolist()
        store.execute('material.update',{'id':'default','patch':{'base_color':[.2,.4,.4]}})
        runner=MaterialFitter(store,manager)
        fit=runner.run({'views':views,'parameters':[{'target':'material:default','property':'base_color','component':0,'bounds':[.01,.99]},
                                                  {'target':'environment','property':'color','component':0,'bounds':[.01,.99]}],
                        'settings':{'spp':16},'max_rmse':.002,'max_evaluations':35,'rank_relative_threshold':.001})
        assert fit['identifiability']['status']=='ambiguous',fit
        assert fit['status']=='ambiguous' and not runner.verify(fit['id'])['passed']
        bad=np.zeros((16,24,3));path=tmp_path/'incompatible.npy';np.save(path,bad)
        views[1]['image']=str(path)
        rejected=runner.run({'views':views,'parameters':[{'target':'material:default','property':'base_color','bounds':[.01,.99]}],
                             'settings':{'spp':16},'max_rmse':.001,'max_evaluations':30})
        assert rejected['status']=='not_converged' and not rejected['passed'],rejected
    finally:manager.close()
