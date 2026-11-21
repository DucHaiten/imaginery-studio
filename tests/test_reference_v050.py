"""Numerical and product-path reference regressions with real decoded raster input."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imaginery.reconstruction import (camera_model, project_points, unproject_depth,
    calibrate_camera, triangulate_correspondences, depth_to_mesh, rasterize_mesh,
    fit_mesh_multiview, silhouette_metrics)
from imaginery.reference import dispatch_reference, evaluate_reference
from imaginery.reconstruction_depth import stereo_depth, calibrate_inverse_depth
from imaginery.reconstruction_images import foreground_mask, visual_hull, estimate_cameras
from imaginery.store import empty_project,ProjectStore
from imaginery.meshes import write_ply


def camera(position=(0,-3,0),projection='perspective',size=96):
    return camera_model({'width':size,'height':size,'position':position,'target':[0,0,0],
        'projection':projection,'fx':90,'fy':90,'calibration':'fixture_measured','scale_status':'metric_fixture'})


def octahedron(scale=(.45,.30,.65)):
    v=np.array([[1,0,0],[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]],float)*scale
    f=np.array([[0,2,4],[2,1,4],[1,3,4],[3,0,4],[2,0,5],[1,2,5],[3,1,5],[0,3,5]])
    return v,f


def source_mesh(root,v,f):
    root.mkdir(exist_ok=True,parents=True);p=root/'input.ply';write_ply(p,v,f)
    s=empty_project('Reference fixture');s['entities']=[{'id':'object','name':'Object','kind':'mesh','visible':True,
        'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'material':'default','params':{},'tags':[],'parent':None,
        'geometry':{'path':'input.ply'}}]
    return s


@pytest.mark.parametrize('projection',['perspective','orthographic'])
def test_metric_projection_depth_roundtrip_and_camera_axes(projection):
    c=camera(projection=projection);v=np.array([[.1,.2,.3],[-.2,0,-.1],[0,.4,0]])
    uv,d=project_points(v,c);assert np.max(abs(unproject_depth(d,c,uv)-v))<1e-12
    assert uv[0,0]>c['cx'] and uv[0,1]<c['cy']
    with pytest.raises(ValueError):camera_model({**c,'world_to_camera':np.diag([-1,1,1,1]).tolist()})


@pytest.mark.parametrize('field,value',[('cx',float('nan')),('cy',float('inf')),('near_m',float('nan')),('near_m',0)])
def test_camera_rejects_nonfinite_projection_controls(field,value):
    with pytest.raises(ValueError,match='finite'):
        camera_model({**camera(),field:value})


def test_camera_calibration_uses_geometry_and_image_correspondence():
    rng=np.random.default_rng(99);v=rng.uniform(-.4,.4,(30,3));c=camera((1,-3,.5));uv,_=project_points(v,c)
    initial=camera((0,-2,0));r=calibrate_camera(v,uv,initial)
    assert r['rms_px']<.0001
    assert not np.allclose(r['camera']['world_to_camera'],initial['world_to_camera'])


def test_triangulation_resolves_depth_and_rejects_zero_parallax():
    cameras={'a':camera((-.4,-3,0)),'b':camera((.4,-3,0))};point=np.array([[.12,.21,.08]])
    track={'id':'p','observations':[{'view_id':k,'xy':project_points(point,c)[0][0].tolist()} for k,c in cameras.items()]}
    result=triangulate_correspondences(cameras,[track]);assert np.linalg.norm(np.array(result['points'][0]['xyz'])-point[0])<1e-9
    cameras['b']=cameras['a'];track['observations'][1]['xy']=track['observations'][0]['xy']
    rejected=triangulate_correspondences(cameras,[track]);assert rejected['rejected'][0]['reason']=='insufficient_parallax'


def test_depth_import_is_metric_and_does_not_bridge_steps():
    c=camera(size=16);depth=np.full((16,16),2.);depth[:,8:]=3.
    mesh=depth_to_mesh(depth,c,max_depth_jump_m=.2);v=mesh['vertices'];f=mesh['faces'];_,z=project_points(v,c)
    assert np.max(np.ptp(z[f],axis=1))<.0001
    assert mesh['provenance']['inferred_triangles']==0
    backed=depth_to_mesh(np.full((16,16),2.),c,backing_thickness_m=.02)
    import trimesh
    assert trimesh.Trimesh(backed['vertices'],backed['faces'],process=False).is_watertight
    assert backed['provenance']['inferred_triangles']>0


def test_joint_fitting_preserves_front_constraints_while_fixing_profile_depth():
    expected,faces=octahedron();start=expected.copy();start[:,1]*=1.8
    views=[]
    for i,c in enumerate([camera(),camera((3,0,0)),camera((1,-2,1))]):
        xy,_=project_points(expected,c)
        views.append({'id':'v'+str(i),'camera':c,'role':'heldout' if i==2 else 'fit',
                      'landmarks':[{'vertex':j,'xy':q.tolist()} for j,q in enumerate(xy)]})
    result=fit_mesh_multiview(start,faces,views,rigidity=.001,prior_weight=.00001,iterations=8)
    assert np.max(np.linalg.norm(result['vertices']-expected,axis=1))<.0001
    assert result['training_views']==['v0','v1'] and result['heldout_views']==['v2']
    hostile=copy.deepcopy(views);hostile[2]['landmarks'][0]['xy']=[10000,10000]
    same=fit_mesh_multiview(start,faces,hostile,rigidity=.001,prior_weight=.00001,iterations=8)
    assert np.allclose(same['vertices'],result['vertices'])


def test_protected_vertices_survive_fitting():
    v,f=octahedron();target=v.copy();target[0,0]+=.2;c=camera();xy,_=project_points(target,c)
    views=[{'id':'front','camera':c,'landmarks':[{'vertex':i,'xy':p.tolist()} for i,p in enumerate(xy)]}]
    result=fit_mesh_multiview(v,f,views,protected_vertices=[0],iterations=3)
    assert np.array_equal(result['vertices'][0],v[0])


def test_outer_outline_fit_preserves_anatomical_apertures_inside_foreground():
    from scipy.ndimage import binary_fill_holes
    # A planar support surface with an intentional central aperture, like an
    # eye socket before the separate eyeball surface is assembled.
    v=np.array([[-.7,0,-.7],[.7,0,-.7],[.7,0,.7],[-.7,0,.7],
                [-.2,0,-.2],[.2,0,-.2],[.2,0,.2],[-.2,0,.2]])
    f=np.array([[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])
    c=camera(projection='orthographic');observed=binary_fill_holes(rasterize_mesh(v,f,c)['mask'])
    result=fit_mesh_multiview(v,f,[{'id':'front','camera':c,'mask':observed,'silhouette_mode':'outer_boundary'}],iterations=3)
    # Raster barycentrics use float32. Unprotected vertices can move by its
    # rounding residual, while the aperture and exterior remain unchanged.
    assert np.max(np.abs(result['vertices']-v))<.000001
    assert np.array_equal(rasterize_mesh(result['vertices'],f,c)['mask'],rasterize_mesh(v,f,c)['mask'])
    assert result['history'][0]['weighted_rms_after']<.00001


def test_reference_evaluation_current_geometry_tamper_and_real_overlays(tmp_path):
    v,f=octahedron();s=source_mesh(tmp_path,v,f);c=camera();rendered=rasterize_mesh(v,f,c)
    rgb=np.full((96,96,3),240,np.uint8);rgb[rendered['mask']]=[80,130,170];Image.fromarray(rgb).save(tmp_path/'input.png')
    config=dispatch_reference('reference.configure',{'entity_id':'object','criteria':{'min_silhouette_iou':.99},
        'views':[{'id':'front','image':'input.png','camera':c,'mask':rendered['mask'].tolist()}]},s,tmp_path)
    s=config['source'];report=evaluate_reference(s,tmp_path)
    assert report['status']=='PASS';assert report['metrics']['minimum_silhouette_iou']==1
    assert Image.open(tmp_path/report['artifacts'][0]['path']).size==(96,96)
    assert evaluate_reference(s,tmp_path)['cache_hit']
    changed=v.copy();changed[:,0]*=2;write_ply(tmp_path/'input.ply',changed,f)
    failed=evaluate_reference(s,tmp_path)
    assert failed['status']=='FAIL' and failed['identity']!=report['identity']


def test_reference_criteria_do_not_claim_likeness_without_observations(tmp_path):
    v,f=octahedron();s=source_mesh(tmp_path,v,f);c=camera()
    s=dispatch_reference('reference.configure',{'entity_id':'object','criteria':{'max_landmark_rms_px':1},
        'views':[{'id':'front','camera':c}]},s,tmp_path)['source']
    assert evaluate_reference(s,tmp_path)['status']=='UNKNOWN'


def test_criteria_override_changes_receipt_and_worst_view_cannot_be_averaged_away(tmp_path):
    v,f=octahedron();s=source_mesh(tmp_path,v,f);c=camera();xy,_=project_points(v,c)
    views=[{'id':'train','camera':c,'landmarks':[{'vertex':i,'xy':p.tolist()} for i,p in enumerate(xy)]},
           {'id':'heldout','role':'heldout','camera':c,'landmarks':[{'vertex':0,'xy':(xy[0]+[8,0]).tolist()}]}]
    s=dispatch_reference('reference.configure',{'entity_id':'object','views':views,'criteria':{'max_landmark_rms_px':10}},s,tmp_path)['source']
    first=evaluate_reference(s,tmp_path);assert first['status']=='PASS'
    second=evaluate_reference(s,tmp_path,{'thresholds':{'max_landmark_rms_px':5}})
    assert second['status']=='FAIL' and not second['cache_hit']
    assert second['metrics']['worst_view_landmark_rms_px']==pytest.approx(8)
    assert second['identity']!=first['identity']


def test_raw_rgb_camera_recovery_has_no_camera_or_correspondence_answers(tmp_path):
    import trimesh
    sphere=trimesh.creation.icosphere(subdivisions=3,radius=.42);sphere.vertices[:,0]-=.25
    box=trimesh.creation.box([.34,.4,.5]);box.vertices+=np.array([.3,.08,-.05])
    mesh=trimesh.util.concatenate([sphere,box]);images=[];truth=[]
    for i,x in enumerate([0,.24,.42]):
        c=camera_model({'width':360,'height':360,'position':[x,-2,.12],'target':[0,0,0],'fov_y':50});truth.append(c)
        raster=rasterize_mesh(mesh.vertices,mesh.faces,c);pixels=np.full((360,360,3),230,np.uint8)
        points=(mesh.vertices[mesh.faces[raster['face_ids'][raster['mask']]]]*raster['barycentric'][raster['mask']][:,:,None]).sum(1)
        colour=np.sin(points@np.array([[163,97,239],[71,-149,181],[133,197,-117]]))
        pixels[raster['mask']]=(120+100*colour).astype(np.uint8)
        path=tmp_path/f'raw{i}.png';Image.fromarray(pixels).save(path)
        # Decode actual file bytes. No camera, silhouette or 3D point reaches estimator.
        images.append(np.asarray(Image.open(path).convert('RGB')))
    result=estimate_cameras(images)
    assert len(result['sparse_points'])>200
    assert result['gauge']=='unit_baseline_not_metric'
    for i in (1,2):
        expected=np.array(truth[i]['world_to_camera'])[:3,:3]@np.array(truth[0]['world_to_camera'])[:3,:3].T
        actual=np.array(result['cameras'][i]['world_to_camera'])[:3,:3]@np.array(result['cameras'][0]['world_to_camera'])[:3,:3].T
        angle=np.degrees(np.arccos(np.clip((np.trace(expected@actual.T)-1)/2,-1,1)))
        assert angle<6
    pair=dispatch_reference('reference.match',{'images':[str(tmp_path/'raw0.png'),str(tmp_path/'raw1.png')]},empty_project(),tmp_path)['result']
    assert pair['status']=='MEASURED_2D_CORRESPONDENCES' and pair['epipolar_inliers']>200
    assert len(pair['inputs'])==2 and pair['scale_status']=='unmeasured'
    assert all(match['nearest_ratio']<.72 for match in pair['matches'])
    with pytest.raises(ValueError,match='left and right'):
        dispatch_reference('reference.match',{'images':[str(tmp_path/'raw0.png')]},empty_project(),tmp_path)


def test_portrait_camera_estimation_generalizes_to_a_second_head_and_pose():
    from imaginery.reconstruction_portrait import load_anatomy,fit_portrait_camera
    anatomy=load_anatomy();points=anatomy['vertices'][anatomy['landmark_vertices']]
    points=points*np.array([1.08,.96,1.03])
    expected=camera_model({'width':640,'height':480,'projection':'orthographic',
        'position':[.6,-1,.35],'target':[0,0,0],'fx':1550,'fy':1550,'cx':299,'cy':207})
    xy,_=project_points(points,expected)
    fitted=fit_portrait_camera(points,xy,640,480)
    assert fitted['rms_px']<.001
    assert fitted['camera']['scale_status']=='assumed_anatomical_face_height'


def test_actual_portrait_detector_uses_raw_public_domain_photograph():
    from imaginery.reconstruction_portrait import detect_portrait,portrait_foreground_mask
    pixels=np.asarray(Image.open(Path(__file__).parent/'fixtures/reference_v050/astronaut.png').convert('RGB'))
    result=detect_portrait(pixels)
    assert result['detected_faces']==1 and result['landmarks'].shape==(478,3)
    assert result['categories'].shape==pixels.shape[:2]
    assert {1,3,4}<=set(np.unique(result['categories']))
    mask=portrait_foreground_mask(pixels,result['categories'],result['landmarks'])
    assert .1<mask.mean()<.9
    assert not np.array_equal(mask,np.ones(mask.shape,bool))


def test_single_photo_preserves_supplied_calibration_through_complete_reconstruction(tmp_path):
    from imaginery.reconstruction_portrait import load_anatomy,detect_portrait,fit_portrait_camera
    path=Path(__file__).parent/'fixtures/reference_v050/astronaut.png'
    image=Image.open(path).convert('RGB');anatomy=load_anatomy()
    detection=detect_portrait(np.asarray(image));detected=detection['landmarks']
    mask=(detection['categories']!=0).astype(np.uint8)*255;mask_path=tmp_path/'supplied-mask.png';Image.fromarray(mask).save(mask_path)
    supplied=fit_portrait_camera(anatomy['vertices'][anatomy['landmark_vertices']],detected[:468],*image.size)['camera']
    supplied['calibration']='supplied_fixture_camera';supplied['scale_status']='assumed_fixture_gauge'
    response=dispatch_reference('reconstruction.portrait',{'images':[{'id':'front','path':str(path),'camera':supplied,'mask':str(mask_path)}],
        'working_image_size':256,'fit_iterations':2,'resolution':40},empty_project(),tmp_path)
    result=response['result'];view=response['source']['reference_pipeline']['views'][0];camera_after=view['camera']
    assert result['independent_editable_3d'] and result['parts']['anatomy']['triangles']>100
    assert camera_after['world_to_camera']==supplied['world_to_camera']
    assert camera_after['calibration']=='supplied_fixture_camera' and camera_after['scale_status']=='assumed_fixture_gauge'
    assert (camera_after['width'],camera_after['height'])==(256,256)
    assert camera_after['fx']==pytest.approx(supplied['fx']*.5)
    assert camera_after['cx']==pytest.approx((supplied['cx']+.5)*.5-.5)
    assert camera_after['cy']==pytest.approx((supplied['cy']+.5)*.5-.5)
    assert view['camera_source']=='supplied_calibration' and 'camera_estimation_after' not in view
    assert view['mask_producer']=='supplied_original_image_mask'
    assert np.array_equal(np.load(tmp_path/view['mask']['path']),np.asarray(Image.fromarray(mask).resize((256,256),Image.Resampling.NEAREST))!=0)
    contact=result['face_envelope']['garment_support_conform']
    assert contact['pipeline_stage']=='after_garment_closure_before_outer_binding_detail_and_appearance'
    assert contact['topology_changed'] is False and contact['visual_acceptance']=='NOT_ASSESSED'
    assert result['evaluation']['status']=='UNKNOWN'


def test_fit_dispatch_returns_native_mesh_proposal_and_project_undo(tmp_path):
    v,f=octahedron();wrong=v.copy();wrong[:,1]*=1.7;s=source_mesh(tmp_path,wrong,f);views=[]
    for i,c in enumerate([camera(),camera((3,0,0)),camera((1,-2,1))]):
        xy,_=project_points(v,c);views.append({'id':'v'+str(i),'camera':c,'role':'heldout' if i==2 else 'fit',
            'landmarks':[{'vertex':j,'xy':p.tolist()} for j,p in enumerate(xy)]})
    s=dispatch_reference('reference.configure',{'entity_id':'object','views':views,'criteria':{'max_landmark_rms_px':.02,'require_heldout':True}},s,tmp_path)['source']
    store=ProjectStore.create(tmp_path,source=s);before=store.snapshot()
    result=dispatch_reference('reference.fit',{'options':{'rigidity':.001,'prior_weight':.00001}},s,tmp_path)
    assert result['result']['after']['status']=='PASS'
    store.execute('source.replace',{'source':result['source']},expected_revision=store.source['revision'])
    assert store.source['entities'][0]['geometry']['path']!='input.ply'
    store.execute('undo');assert store.source['entities']==before['entities']


def test_calibrated_stereo_estimates_metric_depth_from_rgb():
    rng=np.random.default_rng(5);left=(rng.random((48,80))*255).astype(np.uint8);right=np.roll(left,-5,axis=1)
    # Parallel cameras, focal 60 px, baseline .2 m: 5 px disparity means 2.4 m.
    ca=camera_model({'width':80,'height':48,'position':[0,0,0],'target':[0,1,0],'fx':60,'fy':60,'scale_status':'metric_fixture'})
    cb=camera_model({**ca,'world_to_camera':np.array([[1,0,0,-.2],[0,0,-1,0],[0,1,0,0],[0,0,0,1]]).tolist()})
    result=stereo_depth(left,right,ca,cb,near_m=1.5,far_m=4,planes=64,window=7,uniqueness=.01)
    centre=result['depth'][8:-8,14:-14]
    assert np.isfinite(centre).mean()>.75
    assert abs(np.nanmedian(centre)-2.4)<.04


def test_monocular_metric_gauge_requires_two_consistent_anchors():
    relative=np.tile(np.linspace(0,1,16),(16,1));d,report=calibrate_inverse_depth(relative,[{'xy':[0,3],'depth_m':4},{'xy':[15,3],'depth_m':2}])
    assert np.allclose(d[:,0],4) and np.allclose(d[:,-1],2)
    assert report['scale_status']=='metric_from_depth_anchors'
    with pytest.raises(ValueError):calibrate_inverse_depth(relative,[{'xy':[3,3],'depth_m':2}])


@pytest.mark.parametrize('shape',['ellipsoid','box'])
def test_raw_images_auto_mask_and_editable_volume_for_multiple_shapes(tmp_path,shape):
    import trimesh
    mesh=trimesh.creation.icosphere(subdivisions=2,radius=.4) if shape=='ellipsoid' else trimesh.creation.box([.5,.4,.7])
    if shape=='ellipsoid':mesh.vertices*=np.array([.7,.8,1.3])
    images=[]
    for i,position in enumerate([(0,-2,0),(2,0,0),(0,2,0),(-2,0,0)]):
        c=camera(position,projection='orthographic');rendered=rasterize_mesh(mesh.vertices,mesh.faces,c)
        rgb=np.full((96,96,3),[230,232,235],np.uint8);rgb[rendered['mask']]=[50,90,150]
        path=tmp_path/f'view{i}.png';Image.fromarray(rgb).save(path)
        images.append({'id':'view'+str(i),'path':str(path),'camera':c,'role':'heldout' if i==3 else 'fit'})
    result=dispatch_reference('reconstruction.from_images',{'provider':'object','images':images,'bounds':[[-.6,-.6,-.7],[.6,.6,.7]],'resolution':48,
        'criteria':{'min_silhouette_iou':.82,'require_heldout':True}},empty_project(),tmp_path)
    assert result['result']['closed'];assert result['result']['triangles']>100
    assert all(x['method'].startswith('GrabCut') for x in result['result']['provenance']['segmentation'])
    measured=evaluate_reference(result['source'],tmp_path)
    assert measured['status']=='PASS'
    assert all('mask' in v for v in result['source']['reference_pipeline']['views'])


def test_untextured_camera_recovery_reports_degeneracy():
    empty=np.full((64,64,3),128,np.uint8)
    with pytest.raises(ValueError,match='texture'):
        estimate_cameras([empty,empty])


def test_visual_hull_holds_out_opposing_evidence():
    v,f=octahedron();views=[]
    for i,c in enumerate([camera(),camera((3,0,0)),camera((0,3,0))]):
        views.append({'id':str(i),'camera':c,'mask':rasterize_mesh(v,f,c)['mask']})
    mesh=visual_hull(views,[[-.7,-.6,-.8],[.7,.6,.8]],resolution=48)
    assert mesh['closed'] and len(mesh['faces'])>100


def test_reference_depth_model_uses_real_onnx_and_exposes_unmeasured_scale(tmp_path):
    from imaginery.reconstruction_depth import monocular_inverse_depth
    # An image with surfaces, shading and perspective; no depth answer is supplied.
    h,w=112,168;yy,xx=np.indices((h,w));rgb=np.zeros((h,w,3),np.uint8);rgb[:]=[165,195,220]
    rgb[yy>70]=[100,110,120];sphere=((xx-80)/32)**2+((yy-55)/40)**2<1
    shade=(100+100*np.sqrt(np.maximum(0,1-((xx-80)/32)**2-((yy-55)/40)**2))).astype(np.uint8)
    rgb[sphere,0]=shade[sphere];rgb[sphere,1]=shade[sphere]//2;rgb[sphere,2]=40
    result=monocular_inverse_depth(rgb,input_size=140)
    assert result['inverse_depth'].shape==(h,w);assert np.isfinite(result['inverse_depth']).all()
    assert result['scale_status']=='unmeasured' and np.ptp(result['inverse_depth'])>0
    assert result['model_revision']=='c3b67641fd837b2368757101311e5d21e511441e'
