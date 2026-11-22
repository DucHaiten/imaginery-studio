"""Reusable photo-to-portrait provider with observed landmarks and explicit priors.

The anatomical template is CC0 MakeHuman data. Camera and shape are estimated
from the supplied pixels, and every fit uses all training views simultaneously.
MediaPipe labels distinguish hair, visible skin and clothing; a shared silhouette
volume supplies editable hair/clothing envelopes. No subject-specific vertex
indices, photo coordinates, manual patches or identity presets are used.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.optimize import least_squares, linear_sum_assignment
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation

from .store import atomic_json, digest
from .reconstruction import camera_model, project_points, rasterize_mesh, fit_mesh_multiview

_MODELS={}
_LOCK=threading.RLock()


def portrait_package(path=None):
    from .reference import _sha
    package=Path(path) if path else Path(__file__).resolve().parents[2]/'runtime'/'models'/'portrait'
    manifest=json.loads((package/'manifest.json').read_text())
    for name,record in manifest['files'].items():
        if _sha(package/name)!=record['sha256']:raise ValueError('Portrait model package checksum mismatch: '+name)
    return package,manifest


def _detectors(package):
    # Direct embedded Python use also resolves the bundled graphics ABI. Worker
    # launchers already provide this directory before process startup.
    import ctypes,sys
    if sys.platform.startswith('linux'):
        library=Path(os.environ.get('IMAGINERY_ROOT',Path(__file__).resolve().parents[2]))/'runtime'/'lib'/'libGLESv2.so.2'
        if library.is_file():ctypes.CDLL(str(library),mode=ctypes.RTLD_GLOBAL)
    import mediapipe as mp
    key=str(package.resolve())
    with _LOCK:
        if key not in _MODELS:
            face=mp.tasks.vision.FaceLandmarker.create_from_options(mp.tasks.vision.FaceLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(package/'face_landmarker.task')),
                running_mode=mp.tasks.vision.RunningMode.IMAGE,num_faces=4,
                output_facial_transformation_matrixes=True))
            segmenter=mp.tasks.vision.ImageSegmenter.create_from_options(mp.tasks.vision.ImageSegmenterOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(package/'selfie_multiclass.tflite')),
                running_mode=mp.tasks.vision.RunningMode.IMAGE,output_category_mask=True,
                output_confidence_masks=False))
            _MODELS[key]=(face,segmenter)
    return _MODELS[key]


def detect_portrait(image,package=None,*,segment=True,face_index=None):
    """Actual local learned detectors; ambiguous multiple people require selection."""
    import mediapipe as mp
    package,manifest=portrait_package(package);start=time.perf_counter()
    rgb=np.ascontiguousarray(np.asarray(image)[...,:3],dtype=np.uint8)
    detector,segmenter=_detectors(package);mp_image=mp.Image(image_format=mp.ImageFormat.SRGB,data=rgb)
    with _LOCK:
        result=detector.detect(mp_image)
        categories=np.squeeze(segmenter.segment(mp_image).category_mask.numpy_view()).copy() if segment else None
    count=len(result.face_landmarks)
    if count>1 and face_index is None:raise ValueError('Multiple detected faces need an explicit face_index; identity is not inferred')
    if face_index is not None and not 0<=int(face_index)<count:raise ValueError('Requested face_index does not exist')
    index=int(face_index or 0);points=None;transform=None
    if count:
        points=np.array([[p.x*rgb.shape[1],p.y*rgb.shape[0],p.z*rgb.shape[1]] for p in result.face_landmarks[index]])
        transform=np.asarray(result.facial_transformation_matrixes[index]).tolist()
    return {'landmarks':points,'categories':categories,'detected_faces':count,'facial_transform':transform,
            'elapsed_seconds':time.perf_counter()-start,'model_sha256':manifest['files']['face_landmarker.task']['sha256'],
            'segmentation_sha256':manifest['files']['selfie_multiclass.tflite']['sha256'],
            'labels':{'0':'background','1':'hair','2':'body_skin','3':'face_skin','4':'clothes','5':'other'},
            'depth_semantics':'landmark Z is relative network depth, never measured metric depth'}


_EYE_CONTOURS=((33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246),
               (263,249,390,373,374,380,381,382,362,398,384,385,386,387,388,466))


def _anatomical_eye_correspondence(vertices,faces,anchors,reference,eye_centres,face_height):
    """Bind eye landmarks to actual template apertures, not nearest cheek skin.

    The canonical face correspondence is approximate around a deep eye socket.
    Template joint centres and inward-facing connected socket surfaces identify
    the anatomical aperture independently of any subject photographs. Contour
    controls bind to that complete rim; other controls cannot pin its interior.
    """
    import trimesh
    from .reconstruction_surface import boundary_loops
    mesh=trimesh.Trimesh(vertices,faces,process=False);centres=np.asarray(mesh.triangles_center)
    normals=np.asarray(mesh.face_normals);reference=np.asarray(reference,float).reshape(-1,3)[:,[0,2,1]]*np.array([1,-1,1])
    anchors=np.asarray(anchors,int).copy();regions=[];changes=[]
    for contour in _EYE_CONTOURS:
        contour=np.asarray(contour,int)
        centre=np.asarray(eye_centres)[np.argmin(np.abs(np.asarray(eye_centres)[:,0]-vertices[anchors[contour],0].mean()))]
        relative=centres-centre
        selected=(np.einsum('ij,ij->i',normals,relative)<0)&(np.linalg.norm(relative,axis=1)<face_height*.22)
        indices=np.flatnonzero(selected);partial=trimesh.Trimesh(vertices,faces[selected],process=False)
        components=trimesh.graph.connected_components(partial.face_adjacency,nodes=np.arange(len(indices)),min_len=1)
        if not components:raise ValueError('Anatomical eye joint has no connected socket surface')
        component=max(components,key=lambda c:np.asarray(partial.area_faces)[c].sum());socket=faces[indices[component]]
        rings=boundary_loops(socket)
        if len(rings)!=1:raise ValueError('Anatomical eye socket does not have one complete aperture rim')
        rim=rings[0];inside=np.setdiff1d(np.unique(socket),rim)
        source=reference[contour];source_low=source.min(0);source_high=source.max(0)
        target=vertices[rim];target_low=target.min(0);target_high=target.max(0)
        ratio=(target_high-target_low)/np.maximum(source_high-source_low,1e-9)
        mapped=target_low+(reference-source_low)*ratio
        # Rim-bound observations belong to this same correspondence change.
        # Keeping an old brow control on a site reassigned to the lower lid
        # makes two different observed pixels constrain one surface point.
        controls=np.union1d(contour,np.flatnonzero(np.isin(anchors,np.union1d(inside,rim))))
        external=np.setdiff1d(np.unique(faces),inside)
        old=anchors[controls].copy()
        anchors[contour]=rim[cKDTree(vertices[rim]).query(mapped[contour])[1]]
        outside=np.setdiff1d(np.arange(len(anchors)),controls)
        free=np.setdiff1d(external,np.union1d(anchors[outside],anchors[contour]))
        noncontour=np.setdiff1d(controls,contour)
        # Reserve controls outside this aperture and the contour's rim sites.
        # An independent nearest-vertex lookup can otherwise move a corrected
        # brow onto its unchanged neighbour and create the same contradiction.
        if len(free)<len(noncontour):raise ValueError('Anatomical periocular correspondence has too few free exterior vertices')
        distance=np.sum((mapped[noncontour,None,:]-vertices[free][None,:,:])**2,axis=2)
        rows,columns=linear_sum_assignment(distance)
        anchors[noncontour[rows]]=free[columns]
        if len(np.unique(anchors[controls]))!=len(controls) or np.isin(anchors[controls],anchors[outside]).any():
            raise ValueError('Anatomical periocular observations cannot share a surface anchor')
        if np.isin(anchors,inside).any():raise ValueError('A facial landmark still constrains the socket interior')
        changes.extend({'landmark':int(i),'old_vertex':int(a),'vertex':int(anchors[i])} for i,a in zip(controls,old) if a!=anchors[i])
        regions.append({'centre':centre,'faces':socket,'rim':rim,'interior_vertices':inside,
            'contour_landmarks':contour})
    return anchors,regions,{'method':'template eye joints and connected inward-facing socket aperture',
        'subject_images_used':False,'corrected_controls':changes,'socket_interior_landmarks':0}


def load_anatomy(package=None,*,face_height_m=.14605,neck_extent_face_heights=.8):
    """Crop a generic template by semantic face proportions, retaining head and chest."""
    package,manifest=portrait_package(package);mapping=json.loads((package/'face_map.json').read_text())
    vertices=[];faces=[];polygons=[];group='';groups={}
    for line in (package/'makehuman_base.obj').read_text().splitlines():
        fields=line.split()
        if not fields:continue
        if fields[0]=='v':vertices.append([float(x) for x in fields[1:4]])
        elif fields[0]=='g':group=fields[1];groups.setdefault(group,[])
        elif fields[0]=='f':
            ids=[int(x.split('/')[0])-1 for x in fields[1:]];groups[group].extend(ids)
            if group=='body':
                polygons.append(ids)
                faces.extend([[ids[0],ids[i],ids[i+1]] for i in range(1,len(ids)-1)])
    raw=np.asarray(vertices)*.1;faces=np.asarray(faces,int);anchor=np.array(mapping['vertex'],int)
    height=raw[anchor[10],1]-raw[anchor[152],1]
    if not .05<=float(face_height_m)<=.4:raise ValueError('Assumed face height must lie between 50 and 400 mm')
    scale=float(face_height_m)/height
    origin=np.mean(raw[anchor[[33,133,263,362]]],axis=0)
    transformed=(raw-origin)*scale
    vertices=transformed[:,[0,2,1]]*np.array([1,-1,1])
    eyes=[vertices[np.unique(groups[name])].mean(0) for name in ('joint-l-eye','joint-r-eye')]
    anchor,eye_regions,eye_correspondence=_anatomical_eye_correspondence(vertices,faces,anchor,mapping['reference'],eyes,float(face_height_m))
    bottom=vertices[anchor[152],2]-float(neck_extent_face_heights)*face_height_m
    faces=faces[np.min(vertices[faces,2],axis=1)>=bottom]
    used=np.unique(faces);inverse=np.full(len(vertices),-1,int);inverse[used]=np.arange(len(used))
    kept_polygons=[]
    for polygon in polygons:
        if np.min(vertices[polygon,2])>=bottom:kept_polygons.append(inverse[polygon].tolist())
        else:
            for i in range(1,len(polygon)-1):
                triangle=[polygon[0],polygon[i],polygon[i+1]]
                if np.min(vertices[triangle,2])>=bottom:kept_polygons.append(inverse[triangle].tolist())
    for region in eye_regions:
        for key in ('faces','rim','interior_vertices'):region[key]=inverse[region[key]]
    return {'vertices':vertices[used],'faces':inverse[faces],'polygons':kept_polygons,
            'template_vertex_indices':used,
            'landmark_vertices':inverse[anchor],'landmark_weights':np.asarray(mapping['weight']),
            'contour':np.asarray(mapping['contour'],bool),'eye_centres':np.asarray(eyes),
            'eye_regions':eye_regions,'eye_correspondence':eye_correspondence,
            'face_height_m':float(face_height_m),'scale_status':'assumed_anatomical_face_height',
            'template_sha256':manifest['files']['makehuman_base.obj']['sha256'],'license':'CC0-1.0',
            'crop':{'bottom_z_m':float(bottom),'neck_extent_face_heights':float(neck_extent_face_heights)}}


def _anatomical_subdivision_polygons(anatomy):
    """Keep authored quads, splitting only a mixed socket boundary polygon."""
    membership={tuple(sorted(map(int,face))):index+1 for index,region in enumerate(anatomy['eye_regions']) for face in region['faces']}
    polygons=[];tags=[]
    for polygon in anatomy['polygons']:
        triangles=[[polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1)]
        groups=[membership.get(tuple(sorted(face)),0) for face in triangles]
        if len(set(groups))==1:polygons.append(polygon);tags.append(groups[0])
        else:polygons.extend(triangles);tags.extend(groups)
    return polygons,tags


def subdivide_fitted_anatomy(anatomy,fitted,*,levels=2):
    """Refine the current complete anatomical cage and its socket topology.

    No facial disk replaces the ears or neck.  The authored polygon cage and
    the fitted displacement receive the same subdivision operator.  Existing
    semantic vertex IDs remain valid, while actual socket child faces and
    their full boundary cycles are rebound before eye aperture construction.
    """
    from .reconstruction_surface import catmull_clark_surface,boundary_loops
    levels=int(levels)
    if not levels:return copy.deepcopy(anatomy),np.asarray(fitted,float).copy(),{'levels':0,'complete_anatomy_retained':True}
    polygons,tags=_anatomical_subdivision_polygons(anatomy)
    canonical,faces,refined_polygons,triangle_tags=catmull_clark_surface(anatomy['vertices'],polygons,levels=levels,face_tags=tags)
    refined,fitted_faces,_,_=catmull_clark_surface(fitted,polygons,levels=levels,face_tags=tags)
    if not np.array_equal(faces,fitted_faces):raise ValueError('Canonical and fitted anatomical subdivision disagree')
    updated=copy.deepcopy(anatomy);updated.update(vertices=canonical,faces=faces,polygons=[face.tolist() for face in refined_polygons],socket_face_labels=triangle_tags)
    updated['template_vertex_indices']=np.r_[anatomy['template_vertex_indices'],np.full(len(canonical)-len(anatomy['vertices']),-1,int)]
    for index,region in enumerate(updated['eye_regions']):
        socket=faces[triangle_tags==index+1];loops=boundary_loops(socket)
        if len(loops)!=1:raise ValueError('Refined anatomical socket must retain its single complete aperture rim')
        region.update(faces=socket,rim=loops[0],interior_vertices=np.setdiff1d(np.unique(socket),loops[0]))
    report={'method':'Catmull-Clark refinement of complete fitted anatomical polygon cage',
            'levels':levels,'input_vertices':len(fitted),'output_vertices':len(refined),'output_triangles':len(faces),
            'complete_anatomy_retained':True,'ear_and_neck_topology_replaced':False,
            'semantic_vertex_indices_preserved':True,'socket_child_faces_rebound':True,
            'canonical_template_sha256':anatomy['template_sha256']}
    updated['subdivision']=report
    return updated,refined,report


def fit_anatomical_portrait(vertices,faces,views,*,iterations=24,rigidity=65.,prior_weight=.2,
                           max_step_m=.012,robust_px=4.,max_landmark_rms_px=5.,active_set_restarts=16):
    """Fit a coherent anatomy with a canonical orientation active set.

    Every step remains on the original side of each canonical triangle.  A
    local triangle reaching that barrier must not freeze all other features:
    its vertices are held at their current feasible positions, then the full
    coupled system is solved again.  The measured landmark set is unchanged.
    Original cameras with supplied calibration are never refitted.
    """
    base=np.asarray(vertices,float);faces=np.asarray(faces,int);current=base.copy()
    canonical=np.cross(base[faces[:,1]]-base[faces[:,0]],base[faces[:,2]]-base[faces[:,0]])
    denominator=np.maximum(np.einsum('ij,ij->i',canonical,canonical),1e-40)
    protected=np.empty(0,int);history=[];runs=[];camera_updates={};started=time.perf_counter();last=None
    for restart in range(int(active_set_restarts)+1):
        locked=current[protected].copy()
        fit=fit_mesh_multiview(current,faces,views,iterations=int(iterations),rigidity=float(rigidity),
            prior_weight=float(prior_weight),max_step_m=float(max_step_m),robust_px=float(robust_px),
            protected_vertices=protected,displacement_origin=base,
            preserve_reference_orientation=True,prevent_self_intersection=True)
        current=fit['vertices'];last=fit
        if len(protected) and not np.array_equal(current[protected],locked):
            raise ValueError('Anatomical active-set vertices changed during constrained solve')
        residuals={}
        for view in views:
            points=view.get('landmarks',[])
            if not points:continue
            xyz=np.asarray([np.asarray(point['support_weights'])@current[np.asarray(point['support_vertices'],int)]
                            if 'support_vertices' in point else current[point['vertex']] for point in points])
            observed=np.asarray([point['xy'] for point in points])
            if view.get('camera_source')!='supplied_calibration':
                receipt=fit_portrait_camera(xyz,observed,view['camera']['width'],view['camera']['height'],initial=view['camera'])
                view['camera']=receipt['camera'];view['camera_estimation_after']=receipt
                camera_updates[view['id']]=receipt
            if view.get('role')!='heldout':
                projected,_=project_points(xyz,view['camera'])
                residuals[view['id']]=float(np.sqrt(np.mean(np.sum((projected-observed)**2,axis=1))))
        normals=np.cross(current[faces[:,1]]-current[faces[:,0]],current[faces[:,2]]-current[faces[:,0]])
        ratios=np.einsum('ij,ij->i',normals,canonical)/denominator
        if np.any(ratios<=.02):raise ValueError('Anatomical fit crossed its canonical orientation barrier')
        runs.append({'restart':restart,'requested_iterations':int(iterations),'completed_iterations':len(fit['history']),
                     'protected_vertices':protected.tolist(),'locked_position_max_error_m':0.,
                     'minimum_canonical_normal_area_ratio':float(ratios.min()),'landmark_rms_px':residuals,
                     'landmark_counts':{view['id']:len(view.get('landmarks',[])) for view in views if view.get('role')!='heldout'},
                     'line_search_rejections':fit['line_search_rejections'],'elapsed_seconds':fit['elapsed_seconds']})
        history.extend({**row,'active_set_restart':restart} for row in fit['history'])
        if residuals and max(residuals.values())<=float(max_landmark_rms_px):break
        active_faces=np.flatnonzero(ratios<=.021)
        added=np.setdiff1d(np.unique(faces[active_faces]),protected)
        if not len(added):
            # A continuing feasible solve may need its newly calibrated views;
            # a stalled solve with no active face cannot invent a repair.
            if not fit['history']:break
        protected=np.union1d(protected,added)
    result={key:value for key,value in last.items() if key not in {'vertices','faces','history','elapsed_seconds'}}
    result.update(vertices=current,faces=faces,history=history,elapsed_seconds=time.perf_counter()-started,
                  method='coupled multiview anatomical fit with canonical orientation active-set restarts',
                  active_set_history=runs,active_set_locked_vertices=protected.tolist(),
                  camera_updates=camera_updates,observation_set_unchanged=True,
                  orientation_reference='original canonical anatomy at the start of the complete fit',
                  activation_normal_area_ratio=.021,minimum_normal_area_ratio=.02)
    return result


def portrait_foreground_mask(rgb,categories,landmarks=None):
    """Refine actual semantic person predictions at full working image edges."""
    import cv2
    mask=np.asarray(categories).squeeze()!=0
    if not mask.any():raise ValueError('Portrait semantic detector found no foreground person')
    if landmarks is not None:
        components,count=ndimage.label(mask);point=np.mean(landmarks[:468,:2],axis=0);x,y=np.rint(point).astype(int)
        x=np.clip(x,0,mask.shape[1]-1);y=np.clip(y,0,mask.shape[0]-1);selected=components[y,x]
        if selected:mask=components==selected
    seed=np.where(mask,cv2.GC_PR_FGD,cv2.GC_PR_BGD).astype(np.uint8)
    seed[ndimage.binary_erosion(mask,iterations=2)]=cv2.GC_FGD
    seed[ndimage.binary_erosion(~mask,iterations=3)]=cv2.GC_BGD
    if not np.any(seed==cv2.GC_FGD) or not np.any(seed==cv2.GC_BGD):return mask
    bg=np.zeros((1,65),float);fg=bg.copy()
    cv2.grabCut(cv2.cvtColor(np.ascontiguousarray(rgb),cv2.COLOR_RGB2BGR),seed,None,bg,fg,3,cv2.GC_INIT_WITH_MASK)
    refined=ndimage.binary_fill_holes(np.isin(seed,[cv2.GC_FGD,cv2.GC_PR_FGD]))
    # GrabCut can add isolated pixels after the semantic component selection.
    # Even one corner pixel changes a nonfacial camera's entire framing gauge.
    # Keep the connected subject again after colour refinement, using the face
    # seed when available and otherwise the dominant person component.
    components,count=ndimage.label(refined)
    if count:
        sizes=np.bincount(components.ravel());sizes[0]=0;selected=int(np.argmax(sizes))
        if landmarks is not None:
            point=np.mean(landmarks[:468,:2],axis=0);x,y=np.rint(point).astype(int)
            x=np.clip(x,0,refined.shape[1]-1);y=np.clip(y,0,refined.shape[0]-1)
            if components[y,x]:selected=int(components[y,x])
        refined=components==selected
    return refined


def fit_portrait_camera(points,observed,width,height,*,view_role=None,initial=None):
    """Robust weak-perspective pose from actual semantic 3D/2D correspondences."""
    points=np.asarray(points,float);observed=np.asarray(observed,float)[:,:2]
    valid=np.isfinite(points).all(axis=1)&np.isfinite(observed).all(axis=1)
    points=points[valid];observed=observed[valid]
    if len(points)<6:raise ValueError('Portrait camera requires at least six valid detected correspondences')
    scale=max(np.ptp(observed[:,1]),1)/max(np.ptp(points[:,2]),.001)
    roles={'front':(0,-1,0),'right':(1,0,0),'profile':(1,0,0),'left':(-1,0,0),'back':(0,1,0),'elevated':(0,-1,.65),'three_quarter':(.7,-1,.15)}
    if initial is not None:starts=[np.asarray(initial['world_to_camera'])[:3,:3]]
    elif view_role in roles:starts=[np.asarray(camera_model({'width':width,'height':height,'position':roles[view_role],'target':[0,0,0]})['world_to_camera'])[:3,:3]]
    else:starts=[np.asarray(camera_model({'width':width,'height':height,'position':[math.sin(y),-math.cos(y),p],'target':[0,0,0]})['world_to_camera'])[:3,:3] for y in np.radians([-85,-40,0,40,85]) for p in [0,.45]]
    def decode(parameters):
        rotation=Rotation.from_rotvec(parameters[:3]).as_matrix();s=math.exp(parameters[3]);projected=points@rotation[:2].T*s+parameters[4:6]
        return rotation,s,projected
    def residual(parameters):return (decode(parameters)[2]-observed).ravel()
    solutions=[]
    for rotation in starts:
        centre=observed.mean(0)-(points@rotation[:2].T).mean(0)*scale
        p=np.r_[Rotation.from_matrix(rotation).as_rotvec(),np.log(scale),centre]
        fit=least_squares(residual,p,loss='soft_l1',f_scale=3.,max_nfev=150)
        solutions.append(fit)
    best=min(solutions,key=lambda s:np.mean(residual(s.x)**2));rotation,scale,projected=decode(best.x)
    transform=np.eye(4);transform[:3,:3]=rotation;transform[2,3]=1.
    camera=camera_model({'projection':'orthographic','width':width,'height':height,'fx':scale,'fy':scale,
        'cx':best.x[4],'cy':best.x[5],'world_to_camera':transform.tolist(),
        'calibration':'estimated_from_detected_face_and_generic_anatomy','scale_status':'assumed_anatomical_face_height'})
    return {'camera':camera,'rms_px':float(np.sqrt(np.mean(np.sum((projected-observed)**2,axis=1)))),
            'iterations':int(best.nfev),'assumptions':['weak perspective','generic anatomical face scale'],
            'measured':'2D automatic facial landmark detections','estimated':'camera pose, framing and scale'}


def _silhouette_camera(mask,role,vertices,face_camera):
    """Register nonfacial views using a supplied role and observed silhouette bounds."""
    from .reconstruction_images import camera_from_view_role
    camera=camera_from_view_role(mask,role,object_height_m=np.ptp(vertices[:,2]),distance_m=1.)
    projected,_=project_points(vertices,camera);yy,xx=np.nonzero(mask)
    camera['cx']+=float((xx.min()+xx.max())/2-(projected[:,0].min()+projected[:,0].max())/2)
    camera['cy']+=float((yy.min()+yy.max())/2-(projected[:,1].min()+projected[:,1].max())/2)
    return camera


def _shared_silhouette_framing(camera,mask,vertices,vertical_span,z_top):
    """Share metric framing without discarding the prior's projected origin."""
    yy,xx=np.nonzero(mask);scale=(yy.max()-yy.min())/max(vertical_span,.001)
    transform=np.asarray(camera['world_to_camera']);horizontal=np.asarray(vertices)@transform[0,:3]+transform[0,3]
    camera['fx']=camera['fy']=float(scale)
    camera['cx']=float((xx.min()+xx.max())/2-scale*(horizontal.min()+horizontal.max())/2)
    camera['cy']=float(yy.min()+z_top*scale)
    camera['calibration']='supplied_view_role_and_shared_subject_framing'
    return camera


def _observed_bust_extent(view,vertices,anchors,face_height,*,include_cropped=False):
    """Infer the visible lower crop along the anatomical vertical gauge."""
    if view.get('cropped_edges',{}).get('bottom') and not include_cropped:return None
    camera=view['camera'];yy,_=np.nonzero(view['mask']);transform=np.asarray(camera['world_to_camera'])
    normalized=(float(yy.max())-camera['cy'])/camera['fy'];row=transform[1].copy()
    if camera['projection']=='perspective':row-=normalized*transform[2]
    else:row[3]-=normalized
    if abs(row[2])<.25:return None
    centre=np.mean(np.asarray(vertices)[np.asarray(anchors)],axis=0)
    bottom=-(row[0]*centre[0]+row[1]*centre[1]+row[3])/row[2]
    return float((vertices[anchors[152],2]-bottom)/face_height)


def _eyeball_behind_rim(rim,*,front=None):
    """Place a spherical eye behind its fitted eyelid support points.

    A fixed fraction of eye width for depth makes the ball protrude through
    closing lids. The sphere's front hemisphere must lie behind every supplied
    rim sample; its visible cap then changes continuously with lid aperture.
    """
    rim=np.asarray(rim,float);centre=rim.mean(0)
    direction=np.asarray([0.,-1.,0.] if front is None else front,float)
    direction/=np.linalg.norm(direction)
    relative=rim-centre;along=relative@direction
    radial_squared=np.sum(relative*relative,axis=1)-along*along
    span=float(np.max(np.linalg.norm(rim[:,None]-rim[None],axis=2)))
    radius=max(span*.53,float(np.sqrt(radial_squared.max())*1.001))
    clearance=radius*.001
    centre+=direction*(float(np.min(along-np.sqrt(np.maximum(radius*radius-radial_squared,0))))-clearance)
    return centre,radius,clearance


def _open_fitted_eyes(vertices,faces,anatomy,fitted,front):
    """Replace the template's socket bags with true apertures and inner lids.

    Socket ownership comes from anatomical joints and connected inward-facing
    surfaces found by ``load_anatomy``. The complete fitted rim, including its
    oblique samples, positions the globe. Exact triangle/sphere contacts retain
    the real fitted inner-lid walls while removing the socket's backing bag.
    Original landmark indices and positions remain unchanged.
    """
    vertices=np.asarray(vertices,float).copy();faces=np.asarray(faces,int)
    keys={tuple(sorted(map(int,face))) for region in anatomy['eye_regions'] for face in region['faces']}
    remove=np.asarray([tuple(sorted(map(int,face))) in keys for face in faces])
    if int(remove.sum())!=len(keys):
        raise ValueError('The fitted socket surface was not retained intact for aperture construction')
    import trimesh
    from .reconstruction_surface import boundary_loops
    result=faces[~remove];eyes=[];added=[];protected=[];retained_original=0
    direction=np.asarray(front,float);direction/=np.linalg.norm(direction)
    for region in anatomy['eye_regions']:
        rim=np.asarray(region['rim'],int);points=np.asarray(fitted)[rim]
        centre,radius,clearance=_eyeball_behind_rim(points,front=direction)
        target_radius=radius*(1+2e-5);start=len(vertices);rows=vertices.tolist();crossings={};clipped=[]
        distance=np.linalg.norm(vertices-centre,axis=1)-target_radius
        def intersection(a,b):
            key=tuple(sorted((int(a),int(b))))
            if key not in crossings:
                delta=vertices[b]-vertices[a];relative=vertices[a]-centre
                aa=float(np.dot(delta,delta));bb=2*float(np.dot(relative,delta))
                cc=float(np.dot(relative,relative)-target_radius*target_radius)
                discriminant=max(bb*bb-4*aa*cc,0.)
                candidates=[x for x in ((-bb-np.sqrt(discriminant))/(2*aa),(-bb+np.sqrt(discriminant))/(2*aa)) if -1e-10<=x<=1+1e-10]
                if not candidates:raise ValueError('Socket edge has no exact sphere contact')
                estimate=distance[a]/(distance[a]-distance[b])
                t=float(np.clip(min(candidates,key=lambda x:abs(x-estimate)),0,1))
                crossings[key]=len(rows);rows.append((vertices[a]+t*delta).tolist())
            return crossings[key]
        for face in region['faces']:
            polygon=[]
            for a,b in zip(face,np.roll(face,-1)):
                if distance[a]>=0:polygon.append(int(a))
                if (distance[a]<0)!=(distance[b]<0):polygon.append(intersection(a,b))
            polygon=list(dict.fromkeys(polygon))
            if len(polygon)>=3:clipped.extend([[polygon[0],polygon[i],polygon[i+1]] for i in range(1,len(polygon)-1)])
        vertices=np.asarray(rows,float);clipped=np.asarray(clipped,int)
        partial=trimesh.Trimesh(vertices,clipped,process=False)
        components=trimesh.graph.connected_components(partial.face_adjacency,nodes=np.arange(len(clipped)),min_len=1)
        keep=[component for component in components if np.isin(clipped[component],rim).any()]
        if len(keep)!=1:raise ValueError('Fitted eyelid must connect to one socket-rim component')
        retained=clipped[keep[0]];rings=boundary_loops(retained)
        inner=[ring for ring in rings if not np.isin(ring,rim).any()]
        if len(inner)!=1 or len(rings)!=2:
            raise ValueError('Spherical socket cut must leave exactly one true eye aperture')
        contact_error=float(np.max(abs(np.linalg.norm(vertices[inner[0]]-centre,axis=1)-target_radius)))
        if contact_error>radius*1e-7:raise ValueError('Fitted inner lid does not contact its actual sphere')
        original_keys={tuple(sorted(map(int,face))) for face in region['faces']}
        retained_original+=sum(tuple(sorted(map(int,face))) in original_keys for face in retained)
        added.extend(retained.tolist());protected.extend(np.unique(retained))
        eyes.append({'centre':centre,'radius':radius,'clearance':clearance,
                     'rim_vertices':rim,'inner_lid_vertices':inner[0],
                     'sphere_contact_max_error_m':contact_error})
    result=np.vstack([result,np.asarray(added,int)])
    return vertices,result,eyes,np.asarray(protected,int),{
        'method':'exact current socket/sphere cut retaining fitted inner eyelid walls',
        'removed_socket_backing_triangles':int(remove.sum())-retained_original,'true_eye_apertures':len(eyes),
        'inner_lid_triangles':len(added),'original_landmark_positions_preserved':True,
        'sphere_contact_max_error_m':max(x['sphere_contact_max_error_m'] for x in eyes)}


def _supplied_portrait_camera(spec,original_size,working_size):
    """Retain a measured camera while mapping original pixel centres to a resized image."""
    camera=camera_model(spec,width=original_size[0],height=original_size[1])
    if (camera['width'],camera['height'])!=tuple(original_size):
        raise ValueError('Supplied portrait camera dimensions must match the original image')
    sx=working_size[0]/original_size[0];sy=working_size[1]/original_size[1]
    camera.update(width=working_size[0],height=working_size[1],fx=camera['fx']*sx,fy=camera['fy']*sy,
                  cx=(camera['cx']+.5)*sx-.5,cy=(camera['cy']+.5)*sy-.5)
    return camera_model(camera)


def _visible_landmarks(vertices,faces,anchors,observed,camera,weights,contour):
    import trimesh
    mesh=trimesh.Trimesh(vertices=vertices,faces=faces,process=False);normals=np.asarray(mesh.vertex_normals)
    direction=-np.asarray(camera['world_to_camera'])[2,:3]
    facing=normals[anchors]@direction
    projected,depth=project_points(vertices[anchors],camera)
    rendered=rasterize_mesh(vertices,faces,camera);mask=rendered['mask']
    distance,nearest=ndimage.distance_transform_edt(~mask,return_indices=True)
    x,y=np.rint(projected).astype(int).T
    inside=(x>=0)&(x<camera['width'])&(y>=0)&(y<camera['height'])&(depth>camera['near_m'])
    x=np.clip(x,0,camera['width']-1);y=np.clip(y,0,camera['height']-1)
    visible_depth=rendered['depth'][nearest[0,y,x],nearest[1,y,x]]
    tolerance=np.maximum(.0015,2.2*(depth if camera['projection']=='perspective' else 1)/camera['fx'])
    visible=inside&(distance[y,x]<=1.5)&(depth<=visible_depth+tolerance)
    records=[]
    # Side-view far-side points are predictions through an occluder. They must
    # not become measured surface constraints simply because the model emits 478.
    for index,(anchor,xy,confidence,normal_dot) in enumerate(zip(anchors,observed,weights,facing)):
        if anchor<0 or normal_dot<-.05 or not visible[index]:continue
        weight=float(confidence)*(.35 if contour[index] else 1.)
        records.append({'id':'face_'+str(index),'vertex':int(anchor),'xy':xy[:2].tolist(),'weight':weight,
                        'producer':'MediaPipe Face Landmarker','observation':'automatic_2d_estimate'})
    return records


def _projective_texture(vertices,faces,views,images,root,label,*,default_color=(130,100,85),atlas=None):
    """Bake view-selected photo UV charts with actual visibility, keeping provenance."""
    import trimesh
    from .reference import _asset
    vertices=np.asarray(vertices);faces=np.asarray(faces);mesh=trimesh.Trimesh(vertices,faces,process=False)
    centres=vertices[faces].mean(1);normals=np.asarray(mesh.face_normals)
    if atlas is None:
        width=sum(im.shape[1] for im in images);height=max(im.shape[0] for im in images)
        canvas=Image.new('RGB',(width+32,height+32),tuple(default_color));offsets=[];x=0
        for view,im in zip(views,images):
            if view.get('role')!='heldout':
                padded=im.copy();mask=np.asarray(view['mask'],bool)
                distance,nearest=ndimage.distance_transform_edt(~mask,return_indices=True);border=(~mask)&(distance<=8)
                padded[border]=im[nearest[0][border],nearest[1][border]]
                canvas.paste(Image.fromarray(padded),(x,0))
            offsets.append(x);x+=im.shape[1]
        atlas={'image':canvas,'offsets':offsets}
    canvas=atlas['image'];offsets=atlas['offsets'];best=np.full(len(faces),-np.inf);choice=np.full(len(faces),-1,int)
    projections=[]
    for i,(view,im) in enumerate(zip(views,images)):
        camera=view['camera'];xy,z=project_points(centres,camera);projected,_=project_points(vertices,camera);projections.append(projected)
        x,y=np.rint(xy).astype(int).T;valid=(x>=0)&(x<im.shape[1])&(y>=0)&(y<im.shape[0])&(z>camera['near_m'])
        foreground=np.zeros(len(faces),bool);foreground[valid]=view['mask'][y[valid],x[valid]]
        score=normals@(-np.asarray(camera['world_to_camera'])[2,:3]);score=np.where(valid&foreground,score,-np.inf)
        # Centre-depth visibility stops front photos being painted through to the back.
        rendered=rasterize_mesh(vertices,faces,camera,max_dimension=640);rc=rendered['camera'];rxy,rz=project_points(centres,rc);rx,ry=np.rint(rxy).astype(int).T
        rv=(rx>=0)&(rx<rc['width'])&(ry>=0)&(ry<rc['height']);visible=np.zeros(len(faces),bool)
        visible[rv]=np.abs(rendered['depth'][ry[rv],rx[rv]]-rz[rv])<max(.001,2./camera['fx'])
        score=np.where(visible&(score>.05),score,-np.inf)
        if view.get('role')=='heldout':score[:]=-np.inf
        take=score>best;best[take]=score[take];choice[take]=i
    # One chart per source view; vertices shared inside that chart, split at UV seams.
    output_v=[];output_uv=[];output_n=[];output_f=[];lookup={};original_first={}
    vn=np.asarray(mesh.vertex_normals)
    for face_index,face in enumerate(faces):
        selected=int(choice[face_index]);corners=[]
        for vi in face:
            key=(int(vi),selected)
            if key not in lookup:
                lookup[key]=len(output_v);original_first.setdefault(int(vi),len(output_v));output_v.append(vertices[vi]);output_n.append(vn[vi])
                if selected>=0:
                    xy=projections[selected][vi];u=(offsets[selected]+np.clip(xy[0],0,images[selected].shape[1]-1)+.5)/canvas.width;v=(np.clip(xy[1],0,images[selected].shape[0]-1)+.5)/canvas.height
                else:u=(canvas.width-16)/canvas.width;v=(canvas.height-16)/canvas.height
                output_uv.append([u,v])
            corners.append(lookup[key])
        output_f.append(corners)
    folder=Path(root)/'textures'/'reference';folder.mkdir(parents=True,exist_ok=True)
    content=hashlib.sha256(np.asarray(canvas).tobytes()).hexdigest();path=folder/(label+'-'+content[:20]+'.png')
    if not path.exists():canvas.save(path)
    return {'vertices':np.array(output_v),'faces':np.array(output_f),'uv':np.array(output_uv),'normals':np.array(output_n),
            'texture':_asset(path,root),'original_first':original_first,
            'appearance':{'method':'visible-view projective photo atlas','textured_triangles':int((choice>=0).sum()),
                          'unobserved_triangles':int((choice<0).sum()),'captured_illumination':True,
                          'texture_border_padding_px':8,
                          'heldout_images_used_for_texture':False}}


def _semantic_hull_parts(hull,views,categories,face_height,chin_z,locked_skin_vertices=(),*,continuous_boundaries=False):
    """Assign volume surfaces using multi-view semantic evidence and visible sides."""
    import trimesh
    from .reconstruction_appearance import projected_surface_context,_surface_depth,semantic_observation_confidence,registration_uncertainty_prior
    v,f=hull['vertices'],hull['faces'];mesh=trimesh.Trimesh(v,f,process=False)
    centres=v[f].mean(1);normals=np.asarray(mesh.face_normals);votes=np.zeros((len(f),6));observed=np.zeros(len(f),bool)
    training=[(view,labels) for view,labels in zip(views,categories) if view.get('role')!='heldout']
    visibility=projected_surface_context(v,f,[view for view,_ in training])
    uncertainty_prior=registration_uncertainty_prior([view for view,_ in training]);confidence_receipts=[]
    for index,(view,labels) in enumerate(training):
        labels=np.asarray(labels).squeeze();labels=np.where(labels==2,3,labels)
        xy,z=project_points(centres,view['camera']);x,y=np.rint(xy).astype(int).T
        valid=(x>=0)&(x<labels.shape[1])&(y>=0)&(y<labels.shape[0])&(z>view['camera']['near_m'])
        x=np.clip(x,0,labels.shape[1]-1);y=np.clip(y,0,labels.shape[0]-1)
        valid&=view['mask'][y,x]
        facing=np.maximum(0,normals@(-np.asarray(view['camera']['world_to_camera'])[2,:3]))
        depth=_surface_depth(visibility,index,xy)
        visible=np.isfinite(depth)&(np.maximum(z-depth,0)<max(.0015,2.2/view['camera']['fx']))
        confidence,precision,confidence_receipt=semantic_observation_confidence(view,labels,unregistered_prior_px=uncertainty_prior)
        confidence_receipts.append({'view':view['id'],'precision':precision,**confidence_receipt})
        selected=np.flatnonzero(valid&visible&(facing>.08))
        votes[selected,labels[y[selected],x[selected]]]+=facing[selected]**3*confidence[y[selected],x[selected]]*precision
        observed[selected]=True
    known=(votes[:,1:].sum(axis=1)>0)&observed
    semantic,semantic_receipt,fields=_regularize_semantic_faces(mesh,votes,locked_skin_vertices,return_fields=True)
    semantic_receipt['observation_confidence']=confidence_receipts
    # Predictions below the chin that a segmenter calls background remain body
    # envelope priors; they are never silently counted as detected clothing.
    parts={}
    # The shared envelope remains complete: face/skin/background-unknown regions
    # become one skin support rather than holes between separately classified parts.
    semantic[(semantic==1)&(centres[:,2]<=chin_z+face_height*.2)]=3
    semantic[(semantic==4)&(centres[:,2]>=chin_z+face_height*.25)]=3
    if len(locked_skin_vertices):semantic[np.isin(f,np.asarray(locked_skin_vertices,int)).any(axis=1)]=3
    if continuous_boundaries:
        from .reconstruction_surface import partition_surface_fields
        # Preserve explicit anatomical restrictions in the continuous field.
        changed=semantic!=np.argmax(fields,axis=1)
        fields[changed]=0;fields[np.flatnonzero(changed),semantic[changed]]=1
        weight=np.asarray(mesh.area_faces);vertex_fields=np.zeros((len(v),fields.shape[1]));total=np.zeros(len(v))
        for corner in range(3):
            np.add.at(vertex_fields,f[:,corner],fields*weight[:,None]);np.add.at(total,f[:,corner],weight)
        vertex_fields/=np.maximum(total[:,None],1e-30)
        vertex_fields[total==0,3]=1
        partition,partition_receipt=partition_surface_fields(v,f,vertex_fields)
        semantic_receipt['continuous_boundary']=partition_receipt
        skin_ids=partition.get(3,{}).get('original_vertices',np.empty(0,int))
        for label,name in ((1,'hair'),(4,'clothing'),(5,'accessories'),(3,'skin_envelope')):
            if label not in partition:continue
            part=partition[label];source_faces=part.pop('source_faces')
            part.update(observed_triangles=int(observed[source_faces].sum()),
                inferred_from_cropped_edge_triangles=int((~observed[source_faces]).sum()),semantic_assignment=semantic_receipt,
                skin_boundary_vertices=np.flatnonzero(np.isin(part['original_vertices'],skin_ids)),
                method='shared 3D silhouette envelope with continuous observation-weighted semantic boundaries')
            parts[name]=part
        return parts
    for label,name in ((1,'hair'),(4,'clothing'),(5,'accessories'),(-1,'skin_envelope')):
        selected=~np.isin(semantic,[1,4,5]) if label==-1 else semantic==label
        if not selected.any():continue
        used=np.unique(f[selected]);remap=np.full(len(v),-1,int);remap[used]=np.arange(len(used))
        parts[name]={'vertices':v[used],'faces':remap[f[selected]],'normals':np.asarray(mesh.vertex_normals)[used],
                     'original_vertices':used,'observed_triangles':int(np.count_nonzero(observed&selected)),
                     'inferred_from_cropped_edge_triangles':int(np.count_nonzero(~observed&selected)),
                     'semantic_assignment':semantic_receipt,
                     'method':'shared 3D silhouette envelope with observation-weighted mesh-adjacency semantic fields'}
    return parts


def _regularize_semantic_faces(mesh,votes,locked_skin_vertices=(),*,return_fields=False):
    """Propagate class evidence over the actual surface, never through air.

    Euclidean nearest labels can jump from a neck to an unseen jacket front.
    A screened adjacency field fills unobserved regions along connected
    triangles. The face-connected skin region excludes isolated copies of an
    ear projected onto the rear hair by an unregistered secondary photograph.
    This changes inferred ownership, not any reference pixel or fitted point.
    """
    from scipy import sparse
    import trimesh
    votes=np.asarray(votes,float).copy();votes[:,3]+=votes[:,2];votes[:,2]=0;votes[:,0]=0
    count=len(votes);strength=votes.sum(1);known=strength>0
    if not known.any():
        fields=np.zeros_like(votes);fields[:,3]=1
        result=(np.full(count,3,int),{'method':'unobserved anatomical skin prior','observed_faces':0})
        return (*result,fields) if return_fields else result
    adjacency=np.asarray(mesh.face_adjacency);centres=np.asarray(mesh.triangles_center)
    if len(adjacency):
        shared=np.asarray(mesh.face_adjacency_edges)
        edge_length=np.linalg.norm(mesh.vertices[shared[:,0]]-mesh.vertices[shared[:,1]],axis=1)
        distance=np.linalg.norm(centres[adjacency[:,0]]-centres[adjacency[:,1]],axis=1)
        agreement=np.maximum(0,np.einsum('ij,ij->i',mesh.face_normals[adjacency[:,0]],mesh.face_normals[adjacency[:,1]]))
        weight=edge_length/np.maximum(distance,1e-12)*(.15+.85*agreement)**2
        graph=sparse.coo_matrix((np.r_[weight,weight],(np.r_[adjacency[:,0],adjacency[:,1]],
               np.r_[adjacency[:,1],adjacency[:,0]])),shape=(count,count)).tocsr()
        graph=sparse.diags(1/np.maximum(np.asarray(graph.sum(1)).ravel(),1e-12))@graph
    else:graph=sparse.eye(count,format='csr')
    evidence=votes/np.maximum(strength[:,None],1e-30)
    scale=float(np.quantile(strength[known],.75))
    alpha=.88*np.sqrt(np.clip(strength/max(scale,1e-12),0,1))
    locked=np.isin(np.asarray(mesh.faces),np.asarray(locked_skin_vertices,int)).any(1)
    evidence[locked]=0;evidence[locked,3]=1;alpha[locked]=1
    fields=evidence.copy()
    rounds=0
    for rounds in range(160):
        updated=alpha[:,None]*evidence+(1-alpha[:,None])*(graph@fields)
        if np.max(abs(updated-fields))<2e-6:fields=updated;break
        fields=updated
    semantic=np.argmax(fields,axis=1);semantic[fields.sum(1)<=1e-12]=3
    removed=0
    if locked.any():
        selected=semantic==3
        components=trimesh.graph.connected_components(adjacency[selected[adjacency].all(1)],
                    nodes=np.flatnonzero(selected),min_len=1)
        for component in components:
            if locked[component].any():continue
            replacement=fields[component].copy();replacement[:,3]=0;replacement[:,2]=0
            semantic[component]=np.argmax(replacement,axis=1)
            # A component without another observed class remains an explicit
            # prior rather than being discarded from the continuous shell.
            empty=replacement.sum(1)<=1e-12
            semantic[component[empty]]=3
            fields[component]=replacement
            fields[component[empty],3]=1
            removed+=int(np.count_nonzero(~empty))
    empty=fields.sum(1)<=1e-12;fields[empty,3]=1
    result=(semantic,{'method':'screened surface-adjacency semantic field',
        'observed_faces':int(known.sum()),'inferred_faces':int((~known).sum()),
        'iterations':rounds+1,'unanchored_skin_faces_reassigned':removed,
        'euclidean_label_transfer':False})
    return (*result,fields) if return_fields else result


def _visible_skin_support(vertices,faces,views,categories):
    """Skin observed on the fitted support is anatomy, not a hair/cloth handle."""
    import trimesh
    normals=np.asarray(trimesh.Trimesh(vertices,faces,process=False).vertex_normals)
    protected=np.zeros(len(vertices),bool)
    for view,labels in zip(views,categories):
        if view.get('role')=='heldout':continue
        camera=view['camera'];xy,z=project_points(vertices,camera);x,y=np.rint(xy).astype(int).T
        inside=(x>=0)&(x<camera['width'])&(y>=0)&(y<camera['height'])&(z>camera['near_m'])
        ids=np.flatnonzero(inside)
        skin=ndimage.binary_erosion(np.isin(np.asarray(labels).squeeze(),[2,3])&view['mask'],iterations=2)
        rendered=rasterize_mesh(vertices,faces,camera)
        visible=np.abs(rendered['depth'][y[ids],x[ids]]-z[ids])<max(.0015,2.2/camera['fx'])
        facing=normals[ids]@(-np.asarray(camera['world_to_camera'])[2,:3])>.2
        protected[ids]|=skin[y[ids],x[ids]]&visible&facing
    return np.flatnonzero(protected)


def _anatomical_envelope_protection(vertices,faces,landmark_vertices=()):
    """Keep cavities, open rims and sharp anatomical features out of an outer coat.

    MakeHuman's body includes the inside of the mouth and eye sockets. They are
    not scalp vertices merely because no photograph sees their skin category.
    Temporary caps are used only for exterior visibility, never delivered as
    anatomy or as observed geometry.
    """
    import trimesh
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    mesh=trimesh.Trimesh(vertices,faces,process=False)
    edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    _,inverse,counts=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True)
    boundary=edges[counts[inverse]==1];closed_vertices=vertices.copy();caps=[]
    if len(boundary):
        for component in trimesh.graph.connected_components(boundary,min_len=3):
            selected=boundary[np.isin(boundary[:,0],component)&np.isin(boundary[:,1],component)]
            centre=len(closed_vertices);closed_vertices=np.vstack([closed_vertices,vertices[np.asarray(component,int)].mean(0)])
            caps.extend([[int(b),int(a),centre] for a,b in selected])
    closed_faces=np.vstack([faces,np.asarray(caps,int).reshape(-1,3)])
    centre=(vertices.min(0)+vertices.max(0))*.5;span=float(np.linalg.norm(np.ptp(vertices,axis=0)))
    directions=[(1,0,0),(-1,0,0),(0,1,0),(0,-1,0),(0,0,1),(0,0,-1)]
    directions.extend((x,y,z) for x in (-1,1) for y in (-1,1) for z in (-1,1))
    visible=np.zeros(len(faces),bool)
    for direction in directions:
        direction=np.asarray(direction,float);direction/=np.linalg.norm(direction)
        camera=camera_model({'projection':'orthographic','width':384,'height':384,'fx':376/span,'fy':376/span,
            'position':(centre+direction*span*2).tolist(),'target':centre.tolist(),
            'up':[0,1,0] if abs(direction[2])>.99 else [0,0,1]})
        rendered=rasterize_mesh(closed_vertices,closed_faces,camera)
        ids=np.unique(rendered['face_ids'][rendered['mask']]);visible[ids[(ids>=0)&(ids<len(faces))]]=True
    outer=np.zeros(len(vertices),bool);outer[np.unique(faces[visible])]=True
    sharp=mesh.face_adjacency[mesh.face_adjacency_angles>np.radians(50)]
    features=np.zeros(len(vertices),bool)
    if len(sharp):features[np.unique(faces[sharp.ravel()])]=True
    if len(boundary):features[np.unique(boundary)]=True
    for _ in range(2):features[np.unique(faces[features[faces].any(1)])]=True
    cavities=np.zeros(len(vertices),bool)
    anchors=np.asarray(landmark_vertices,int)
    if len(anchors)>=468:
        # Open sockets are externally visible until the separate eyeballs are
        # installed. Use their semantic anatomical controls to keep orbital
        # walls fixed as well; visibility alone cannot classify these bowls.
        for ids in ([33,133,159,145],[263,362,386,374]):
            rim=vertices[anchors[ids]];radius=float(np.linalg.norm(rim[0]-rim[1])*.53)
            eye=rim.mean(0);eye[1]+=radius*.78
            cavities|=np.linalg.norm(vertices-eye,axis=1)<=radius*1.8
        mouth=vertices[anchors[[13,14,78,308]]];centre=mouth.mean(0)
        mouth_width=float(np.linalg.norm(mouth[2]-mouth[3]))
        face_height=abs(float(vertices[anchors[10],2]-vertices[anchors[152],2]))
        relative=vertices-centre
        cavities|=(np.abs(relative[:,0])<mouth_width*.6)&(np.abs(relative[:,2])<mouth_width*.5)&(relative[:,1]>=0)&(relative[:,1]<face_height*.65)
    protected=(~outer)|features|cavities
    return np.flatnonzero(protected),{'method':'capped anatomical exterior visibility and protected anatomical creases',
        'exterior_directions':len(directions),'internal_or_unresolved_vertices':int((~outer).sum()),
        'crease_or_open_rim_vertices':int(features.sum()),'protected_vertices':int(protected.sum()),
        'semantic_orbital_or_oral_vertices':int(cavities.sum()),
        'temporary_caps_delivered':False}


def _continuous_anatomical_envelope(vertices,faces,hull,anchors,face_height,*,protected_vertices=()):
    """Fit one continuous head/bust topology to the common observed envelope.

    Facial controls retain the joint fit. Elsewhere, oriented nearest-surface
    targets and a smooth displacement field follow hair/garment extent without
    adding a second overlapping face, neck or cropped-edge curtain.
    """
    import trimesh
    from scipy import sparse
    from scipy.sparse.linalg import spsolve
    from .reconstruction import laplacian_matrix
    vertices=np.asarray(vertices,float);faces=np.asarray(faces,int)
    base=trimesh.Trimesh(vertices,faces,process=False);envelope=trimesh.Trimesh(hull['vertices'],hull['faces'],process=False)
    triangles=np.asarray(envelope.triangles);tree=cKDTree(triangles.mean(1));_,candidate=tree.query(vertices,k=min(16,len(triangles)))
    if candidate.ndim==1:candidate=candidate[:,None]
    repeated=np.repeat(vertices,candidate.shape[1],axis=0)
    points=trimesh.triangles.closest_point(triangles[candidate.ravel()],repeated).reshape(len(vertices),-1,3)
    distance=np.linalg.norm(points-vertices[:,None],axis=2)
    alignment=np.einsum('ik,ijk->ij',np.asarray(base.vertex_normals),np.asarray(envelope.face_normals)[candidate])
    score=distance+np.maximum(.15-alignment,0)*face_height*.3
    desired=points[np.arange(len(vertices)),np.argmin(score,axis=1)]-vertices
    normals=np.asarray(base.vertex_normals)
    # Hair and clothing extend the anatomical support outwards. A nearest
    # envelope point also carries tangential motion, particularly at a cropped
    # collar; transferring that component slides neck vertices into folds.
    desired_offset=np.clip(np.einsum('ij,ij->i',desired,normals),0,face_height*.4)
    facial=np.unique(np.asarray(anchors,int));facial=facial[facial>=0]
    distance_to_face=cKDTree(vertices[facial]).query(vertices)[0]
    influence=np.clip((distance_to_face-face_height*.025)/(face_height*.11),0,1)
    # Keep the anatomical surface between facial controls, not just individual
    # detected landmarks. Otherwise a hair/garment silhouette can pull a free
    # forehead or cheek vertex between two fixed facial anchors into a dent.
    protected=distance_to_face<=face_height*.075
    protected[np.asarray(protected_vertices,int)]=True
    influence[protected]=0
    lap=laplacian_matrix(vertices,faces);weight=influence**2+.002
    matrix=sparse.diags(weight)+3.*(lap.T@lap);rhs=desired_offset*influence*weight
    free=np.flatnonzero(~protected);delta=np.zeros_like(vertices)
    offset=np.zeros(len(vertices));offset[free]=spsolve(matrix[free][:,free],rhs[free])
    offset=np.clip(offset,0,face_height*.4);delta=normals*offset[:,None]
    base_cross=np.cross(vertices[faces[:,1]]-vertices[faces[:,0]],vertices[faces[:,2]]-vertices[faces[:,0]])
    step=1.
    for _ in range(16):
        current=vertices+delta*step;cross=np.cross(current[faces[:,1]]-current[faces[:,0]],current[faces[:,2]]-current[faces[:,0]])
        bad=np.einsum('ij,ij->i',cross,base_cross)<=np.einsum('ij,ij->i',base_cross,base_cross)*.02
        if not bad.any():break
        step*=.5
    delta*=step;final=vertices+delta
    return final,{'method':'single continuous anatomical topology, outward normal envelope and regularized scalar offset',
                  'protected_facial_vertices':int(protected.sum()),'max_displacement_m':float(np.linalg.norm(delta,axis=1).max()),
                  'global_orientation_step':step,'tangential_transfer':False,'overlapping_face_backing':False,
                  'unobserved_geometry':'smooth anatomical continuation, not measured surface detail'}


def _anatomical_face_on_envelope(hull,vertices,faces,views):
    """Keep a closed fitted bust envelope and place detailed anatomy over its face.

    The silhouette volume supplies skull, neck and garment extent. Its front
    face backing follows the detailed anatomical depth a little behind the
    visible skin, so it cannot occlude the nose/eyes or leave an open head.
    """
    import cv2,trimesh
    primary=min((v for v in views if v.get('landmarks') and v['role']!='heldout'),key=lambda v:abs(np.asarray(v['camera']['world_to_camera'])[2,0]))
    camera=primary['camera'];region=np.zeros((camera['height'],camera['width']),np.uint8)
    contour=cv2.convexHull(np.asarray([p['xy'] for p in primary['landmarks']],np.float32)).astype(np.int32)
    cv2.fillConvexPoly(region,contour,1);region=cv2.dilate(region,np.ones((9,9),np.uint8)).astype(bool)
    rendered=rasterize_mesh(vertices,faces,camera);direction=np.asarray(camera['world_to_camera'])[2,:3]
    hverts=hull['vertices'].copy();hm=trimesh.Trimesh(hverts,hull['faces'],process=False);xy,z=project_points(hverts,camera);x,y=np.rint(xy).astype(int).T
    inside=(x>=0)&(x<camera['width'])&(y>=0)&(y<camera['height']);selected=np.zeros(len(hverts),bool)
    selected[inside]=region[y[inside],x[inside]]&rendered['mask'][y[inside],x[inside]]
    selected&=np.asarray(hm.vertex_normals)@(-direction)>.1
    weight=ndimage.distance_transform_edt(region)
    ids=np.flatnonzero(selected);blend=np.clip(weight[y[ids],x[ids]]/8,0,1)
    desired=rendered['depth'][y[ids],x[ids]]+.002
    hverts[ids]+=(desired-z[ids])[:,None]*direction*blend[:,None];hull['vertices']=hverts
    mesh=trimesh.Trimesh(vertices,faces,process=False);centres=vertices[faces].mean(1);xy,_=project_points(centres,camera);x,y=np.rint(xy).astype(int).T
    valid=(x>=0)&(x<camera['width'])&(y>=0)&(y<camera['height']);keep=np.zeros(len(faces),bool)
    keep[valid]=region[y[valid],x[valid]];keep&=np.asarray(mesh.face_normals)@(-direction)>-.1
    landmark_set=np.unique([p['vertex'] for view in views for p in view.get('landmarks',[])])
    keep|=np.isin(faces,landmark_set).any(axis=1)
    return faces[keep],{'method':'closed silhouette bust with anatomical face-depth backing','backing_offset_m':.002,
                        'warped_envelope_vertices':int(selected.sum()),'retained_facial_triangles':int(keep.sum())}


def _refine_outer_surface(vertices,faces,protected_vertices,face_height,*,relax_surface=True):
    """Resolve coarse scalp/garment facets while retaining every facial control.

    Every selected edge is split in all incident triangles, so adaptive
    subdivision introduces neither cracks nor independent part boundaries.
    Original vertex indices remain stable for semantic facial correspondence.
    """
    from .reconstruction import laplacian_matrix
    vertices=np.asarray(vertices,float).copy();faces=np.asarray(faces,int).copy()
    original_count=len(vertices);protected=np.zeros(len(vertices),bool);protected[np.asarray(protected_vertices,int)]=True
    limit=float(face_height)*.06;rounds=0
    for _ in range(3):
        edges=np.sort(np.stack([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]],axis=1).reshape(-1,2),axis=1)
        unique,inverse=np.unique(edges,axis=0,return_inverse=True)
        split=np.linalg.norm(vertices[unique[:,0]]-vertices[unique[:,1]],axis=1)>limit
        # A protected anatomical patch carries actual socket/rim topology as
        # well as positions. Splitting its internal edges invalidates that
        # correspondence even if the old vertices themselves never move.
        split&=~protected[unique].all(1)
        if not split.any():break
        selected=unique[split];midpoints=np.full(len(unique),-1,int);midpoints[split]=np.arange(len(selected))+len(vertices)
        vertices=np.vstack([vertices,vertices[selected].mean(1)])
        protected=np.r_[protected,protected[selected].any(1)]
        mids=midpoints[inverse].reshape(-1,3);new_faces=[]
        for face,mid in zip(faces,mids):
            count=int(np.count_nonzero(mid>=0));a,b,c=map(int,face);m0,m1,m2=map(int,mid)
            if count==0:new_faces.append([a,b,c])
            elif count==3:new_faces.extend([[a,m0,m2],[m0,b,m1],[m2,m1,c],[m0,m1,m2]])
            elif count==1:
                k=int(np.flatnonzero(mid>=0)[0]);a,b,c=map(int,np.roll(face,-k));m=int(mid[k])
                new_faces.extend([[a,m,c],[m,b,c]])
            else:
                missing=int(np.flatnonzero(mid<0)[0]);k=(missing+1)%3
                a,b,c=map(int,np.roll(face,-k));m0,m1,_=map(int,np.roll(mid,-k))
                new_faces.extend([[b,m1,m0],[a,m0,c],[m0,m1,c]])
        faces=np.asarray(new_faces,int);rounds+=1
    before=vertices.copy();lap=laplacian_matrix(vertices,faces)
    for amount in ((.3,-.31,.3,-.31) if relax_surface else ()):
        delta=-amount*(lap@vertices);delta[protected]=0
        normal=np.cross(vertices[faces[:,1]]-vertices[faces[:,0]],vertices[faces[:,2]]-vertices[faces[:,0]])
        step=1.
        for _ in range(12):
            candidate=vertices+delta*step
            changed=np.cross(candidate[faces[:,1]]-candidate[faces[:,0]],candidate[faces[:,2]]-candidate[faces[:,0]])
            if np.all(np.einsum('ij,ij->i',normal,changed)>0):vertices=candidate;break
            step*=.5
    return vertices,faces,{'method':'conforming adaptive subdivision and protected Taubin surface relaxation',
        'original_vertices':original_count,'vertices':len(vertices),'triangles':len(faces),'subdivision_rounds':rounds,
        'target_edge_m':limit,'max_relaxation_m':float(np.linalg.norm(vertices-before,axis=1).max()),
        'relax_surface':bool(relax_surface),
        'protected_patch_topology_preserved':True,
        'original_semantic_vertex_indices_preserved':True,'protected_vertices':int(protected.sum())}


def prepare_portrait_surfaces(anatomy,coarse_fitted,views,categories,*,options=None):
    """Prepare production anatomy and observed layers before their contact binding.

    This stage is independently callable for native clay observation before
    expensive detail growth and photo baking.  It changes no project files.
    """
    from .reconstruction_images import visual_hull
    args=dict(options or {});coarse_faces=anatomy['faces']
    anchor_view=min((view for view in views if view.get('landmarks') and view.get('role')!='heldout'),
                    key=lambda view:abs(np.asarray(view['camera']['world_to_camera'])[2,0]))
    anatomy,fitted,subdivision_receipt=subdivide_fitted_anatomy(anatomy,coarse_fitted,levels=2)
    faces=anatomy['faces'];anchors=anatomy['landmark_vertices']
    # Refit camera only from the fitted anatomy. A held-out camera can be
    # registered to its own detections, but its image never alters the mesh.
    for view in views:
        if view.get('landmarks') and view.get('camera_source')!='supplied_calibration':
            points=np.array([fitted[p['vertex']] for p in view['landmarks']]);observed=np.array([p['xy'] for p in view['landmarks']])
            receipt=fit_portrait_camera(points,observed,view['camera']['width'],view['camera']['height'],initial=view['camera'])
            view['camera']=receipt['camera'];view['camera_estimation_after']=receipt
    # All visible silhouettes intersect one shared volume. It is used for
    # separate hair and clothing surfaces, never as an anatomical face substitute.
    extent=np.ptp(fitted,axis=0);bounds=np.stack([fitted.min(0),fitted.max(0)])
    bounds[0]-=np.array([.15,.2,.05])*anatomy['face_height_m'];bounds[1]+=np.array([.15,.2,.4])*anatomy['face_height_m']
    training=[v for v in views if v['role']!='heldout']
    import trimesh
    anatomical_mesh=trimesh.Trimesh(coarse_fitted,coarse_faces,process=False)
    offset=float(args.get('surface_prior_offset_m',anatomy['face_height_m']*.18))
    hull=visual_hull(training,bounds,resolution=int(args.get('resolution',80)),
        shape_prior={'vertices':coarse_fitted,'faces':coarse_faces,'normals':np.asarray(anatomical_mesh.vertex_normals),'max_offset_m':offset})
    smoothed=trimesh.Trimesh(hull['vertices'],hull['faces'],process=False)
    trimesh.smoothing.filter_taubin(smoothed,lamb=.4,nu=.42,iterations=6)
    hull['smoothing_max_displacement_m']=float(np.linalg.norm(smoothed.vertices-hull['vertices'],axis=1).max())
    hull['vertices']=np.asarray(smoothed.vertices)
    # Hair and clothes are layers over complete anatomy.  A face-contour graft
    # discarded the ears and made a long triangle fan across the temples.  The
    # observed envelope now supplies only the real outer extensions; every
    # anatomical ear, neck and facial surface retains its authored edge flow.
    from .reconstruction_surface import blend_surface_envelopes,surface_self_intersections
    from scipy.spatial import cKDTree
    # A real ear may be an isolated skin island on the outer hair envelope.
    # Preserve it when registered source pixels see nearby current anatomy;
    # facial-anchor connectivity alone would incorrectly fill that opening.
    seed_records=[(view,label) for view,label in zip(views,categories) if view.get('role')!='heldout'
        and (view.get('camera_source')=='supplied_calibration' or any(view.get(key,{}).get('rms_px') is not None
             for key in ('camera_estimation_after','camera_estimation')))]
    observed_skin=_visible_skin_support(fitted,faces,[x[0] for x in seed_records],[x[1] for x in seed_records])
    seed_distance=anatomy['face_height_m']*.035
    def anatomical_skin_seeds(current):
        tree=cKDTree(current);distance,nearest=tree.query(fitted[observed_skin])
        return np.union1d(tree.query(fitted[anchors])[1],nearest[distance<=seed_distance])
    hull_skin_seeds=anatomical_skin_seeds(hull['vertices'])
    envelope_parts=_semantic_hull_parts(hull,views,categories,anatomy['face_height_m'],float(fitted[anchors[152],2]),hull_skin_seeds)
    skin_weight=np.zeros(len(hull['vertices']));extension_weight=np.zeros(len(hull['vertices']))
    for name,part in envelope_parts.items():
        triangles=part['original_vertices'][part['faces']];points=hull['vertices'][triangles]
        area=np.linalg.norm(np.cross(points[:,1]-points[:,0],points[:,2]-points[:,0]),axis=1)
        weight=skin_weight if name=='skin_envelope' else extension_weight
        np.add.at(weight,triangles.ravel(),np.repeat(area,3))
    extension_weight/=np.maximum(skin_weight+extension_weight,1e-12)
    hull['vertices'],hull['faces'],skin_receipt=blend_surface_envelopes(coarse_fitted,coarse_faces,hull['vertices'],hull['faces'],
        extension_weight,voxel_size_m=anatomy['face_height_m']/45)
    face_envelope_receipt={'method':'complete fitted refined anatomy with independent observed hair and clothing layers',
        'anatomical_subdivision':subdivision_receipt,'face_contour_graft_used':False,
        'anatomical_semantic_seeds':{'observed_skin_vertices':len(observed_skin),'contact_distance_limit_m':seed_distance,
            'registered_views':[x[0]['id'] for x in seed_records],
            'method':'source-visible current anatomical skin near the envelope preserves real isolated ear openings'},
        'anatomical_extension_support':skin_receipt,
        'observed_envelope':{k:v for k,v in hull.items() if k not in ('vertices','faces','normals')}}
    hull['vertices'],hull['faces'],surface_receipt=_refine_outer_surface(
        hull['vertices'],hull['faces'],[],anatomy['face_height_m'],relax_surface=True)
    face_envelope_receipt['surface_refinement']=surface_receipt
    if anchor_view.get('cropped_edges',{}).get('bottom') and args.get('trim_unobserved_bust',True):
        from .reconstruction_surface import clip_closed_surface,observed_surface_crop_plane
        plane,crop_receipt=observed_surface_crop_plane(hull['vertices'],hull['faces'],views,
            allowance_m=anatomy['face_height_m']*.02)
        if plane is not None:
            hull['vertices'],hull['faces'],cap_receipt=clip_closed_surface(hull['vertices'],hull['faces'],*plane)
            crop_receipt['cap']=cap_receipt
        face_envelope_receipt['observed_bust_crop']=crop_receipt
    from .portrait_detail import portrait_frame
    current_frame=portrait_frame(anatomy,fitted)
    continuous,faces,fitted_eyes,lid_vertices,eye_receipt=_open_fitted_eyes(
        fitted,faces,anatomy,fitted,current_frame['front'])
    missing_anchors=np.setdiff1d(anchors,np.unique(faces))
    if len(missing_anchors):raise ValueError('Eye opening removed anatomical observation anchors from the delivered surface')
    eye_receipt['semantic_landmarks_retained']=len(anchors)
    eye_receipt['unique_semantic_vertices_retained']=len(np.unique(anchors))
    eye_receipt['semantic_position_max_error_m']=float(np.max(np.linalg.norm(continuous[anchors]-fitted[anchors],axis=1)))
    face_envelope_receipt['eye_apertures']=eye_receipt
    collisions=surface_self_intersections(continuous.astype(np.float32),faces)
    if len(collisions):raise ValueError('Refined anatomical surface has self intersections: '+str(len(collisions)))
    face_envelope_receipt['nonadjacent_intersections']=0
    face_envelope_receipt['adjacent_overlaps']=0
    hull_skin_seeds=anatomical_skin_seeds(hull['vertices'])
    parts=_semantic_hull_parts(hull,views,categories,anatomy['face_height_m'],float(fitted[anchors[152],2]),
        hull_skin_seeds,continuous_boundaries=True)
    discarded=parts.pop('skin_envelope',None)
    face_envelope_receipt['envelope_skin_triangles_not_delivered']=len(discarded['faces']) if discarded is not None else 0
    for part in parts.values():part['method']='observed hair or garment envelope over complete fitted anatomy'
    anatomy_mesh=trimesh.Trimesh(continuous,faces,process=False)
    parts['anatomy']={'vertices':continuous,'faces':faces,'normals':np.asarray(anatomy_mesh.vertex_normals),
        'original_vertices':np.arange(len(continuous)),
        'method':'complete fitted head, ears, neck and upper chest with refined anatomical polygon topology'}
    if 'clothing' in parts:
        from .reconstruction_surface import close_unobserved_crop_boundaries
        clothing=parts['clothing'];before_count=len(clothing['vertices'])
        clothing['vertices'],clothing['faces'],closure=close_unobserved_crop_boundaries(
            clothing['vertices'],clothing['faces'],views,up=current_frame['up'])
        clothing['original_vertices']=np.r_[clothing['original_vertices'],np.full(len(clothing['vertices'])-before_count,-1,int)]
        clothing['normals']=np.asarray(trimesh.Trimesh(clothing['vertices'],clothing['faces'],process=False).vertex_normals)
        face_envelope_receipt['unobserved_garment_closure']=closure
    from .portrait_body_contact import conform_portrait_parts
    parts, garment_support_receipt = conform_portrait_parts(
        parts, anatomy, views, categories, current_frame,
        max_iterations=args.get('garment_support_iterations', 16))
    face_envelope_receipt['garment_support_conform'] = garment_support_receipt
    # Eyeballs are independent editable surfaces anchored to template eye joints.
    for eye_index,eye in enumerate(fitted_eyes):
        centre,radius,clearance=eye['centre'],eye['radius'],eye['clearance']
        sphere=trimesh.creation.uv_sphere(radius=radius,count=[24,24]);ev=np.asarray(sphere.vertices)+centre
        parts['eye_'+str(eye_index)]={'vertices':ev,'faces':np.asarray(sphere.faces),
            'method':'anatomical sphere fitted behind the complete current eyelid aperture','radius_m':radius,'rim_clearance_m':clearance}
    return {'parts':parts,'anatomy':anatomy,'fitted':fitted,'face_envelope_receipt':face_envelope_receipt,'offset':offset}


def finish_portrait_contacts(surface):
    """Bind the current editable layers with the unchanged production mesh gates."""
    parts=surface['parts'];anatomy=surface['anatomy'];face_envelope_receipt=surface['face_envelope_receipt']
    from .portrait_detail import bind_outer_layer
    face_envelope_receipt['layer_contact']={}
    for name in ('hair','clothing'):
        if name not in parts:continue
        parts[name],contact_receipt=bind_outer_layer(parts[name],parts['anatomy'],face_height=anatomy['face_height_m'],kind=name)
        face_envelope_receipt['layer_contact'][name]=contact_receipt
    parts={'anatomy':parts.pop('anatomy'),**parts}
    surface['parts']=parts
    return surface


def build_portrait_surfaces(anatomy,coarse_fitted,views,categories,*,options=None):
    """Compatibility wrapper over the exact resumable production stages."""
    surface=prepare_portrait_surfaces(anatomy,coarse_fitted,views,categories,options=options)
    surface=finish_portrait_contacts(surface)
    return surface['parts'],surface['anatomy'],surface['fitted'],surface['face_envelope_receipt'],surface['offset']


def _merge_portrait_payload(payload,source,args):
    from .reference import _replace_or_add
    proposal=_replace_or_add(source,payload['entity'],args)
    proposal['materials'].update(copy.deepcopy(payload['materials']))
    proposal['reference_pipeline']=copy.deepcopy(payload['reference_pipeline'])
    refs={r['id']:r for r in proposal.get('references',[]) if 'id' in r}
    refs.update({r['id']:copy.deepcopy(r) for r in payload['references']});proposal['references']=list(refs.values())
    if args.get('set_camera',True):proposal['camera']=copy.deepcopy(payload['preview_camera'])
    return proposal


def prepare_portrait_observations(args,root,folder,*,detections=None):
    """Decode and register the actual source observations for both entrypoints."""
    from .reference import _resolve,_asset,_array,_persist_array
    root=Path(root);folder=Path(folder);package,_=portrait_package(args.get('portrait_package'))
    records=[{'path':v} if isinstance(v,str) else copy.deepcopy(v) for v in args['images']]
    folder.mkdir(parents=True,exist_ok=True);anatomy=load_anatomy(package,face_height_m=args.get('assumed_face_height_m',.14605),neck_extent_face_heights=args.get('neck_extent_face_heights',.8))
    vertices=anatomy['vertices'];faces=anatomy['faces'];anchors=anatomy['landmark_vertices'];views=[];images=[];categories=[];masks=[];receipts=[];detected_points=[]
    timing={};stage=time.perf_counter();max_dimension=int(args.get('working_image_size',960))
    for index,record in enumerate(records):
        path=_resolve(record['path'],root);image=Image.open(path).convert('RGB');original_size=image.size
        if max(image.size)>max_dimension:image.thumbnail((max_dimension,max_dimension),Image.Resampling.LANCZOS)
        rgb=np.asarray(image);image_id=record.get('id','view_'+str(index));work_path=folder/(image_id+'-working.png');image.save(work_path)
        detection=detect_portrait(rgb,package,face_index=record.get('face_index')) if detections is None else detections[index]
        labels=detection['categories']
        detected_points.append(detection['landmarks'])
        if record.get('mask') is not None:
            original_mask=np.asarray(_array(record['mask'],root,image=True))
            if original_mask.shape!=(original_size[1],original_size[0]) or not np.isfinite(original_mask).all():
                raise ValueError('Supplied portrait mask must contain finite pixels matching the original image dimensions')
            mask=np.asarray(Image.fromarray((original_mask!=0).astype(np.uint8)).resize(image.size,Image.Resampling.NEAREST),bool)
            if not mask.any():raise ValueError('Supplied portrait mask contains no foreground')
        else:mask=portrait_foreground_mask(rgb,labels,detection['landmarks'])
        categories.append(labels);masks.append(mask);images.append(rgb)
        detected=detection['landmarks'];view={'id':image_id,'role':record.get('role','fit'),'image':_asset(work_path,root),'mask':mask,
              'original_image':_asset(path,root),'original_size':list(original_size),'working_scale':[image.width/original_size[0],image.height/original_size[1]],
              'semantic_labels':_persist_array(labels,root,image_id+'-semantic')}
        view['mask_producer']='supplied_original_image_mask' if record.get('mask') is not None else 'MediaPipe multiclass foreground refined by colour-boundary GrabCut; automatically estimated observation'
        if isinstance(record.get('mask'),(str,dict)):
            value=record['mask'];view['original_mask']=_asset(_resolve(value['path'] if isinstance(value,dict) else value,root),root)
        view['cropped_edges']={'top':bool(mask[1:3].any()),'bottom':bool(mask[-3:-1].any()),
                               'left':bool(mask[:,1:3].any()),'right':bool(mask[:,-3:-1].any())}
        view['crop_semantics']='image-edge foreground continues into an unobserved region; bounded anatomical completion is a prior'
        if record.get('camera') is not None:
            view['camera']=_supplied_portrait_camera(record['camera'],original_size,image.size)
            view['camera_source']='supplied_calibration'
            if detected is not None:
                view['landmarks']=_visible_landmarks(vertices,faces,anchors,detected[:468],view['camera'],anatomy['landmark_weights'],anatomy['contour'])
                view['detected_face_landmarks']=_persist_array(detected,root,image_id+'-detected-landmarks')
        elif detected is not None:
            receipt=fit_portrait_camera(vertices[anchors],detected[:468],image.width,image.height,view_role=record.get('view_role'))
            initialization=receipt;registration=[]
            for _ in range(2):
                visible_points=_visible_landmarks(vertices,faces,anchors,detected[:468],receipt['camera'],anatomy['landmark_weights'],anatomy['contour'])
                if len(visible_points)<6:break
                receipt=fit_portrait_camera(vertices[[p['vertex'] for p in visible_points]],np.asarray([p['xy'] for p in visible_points]),
                    image.width,image.height,initial=receipt['camera'])
                registration.append({'visible_landmarks':len(visible_points),'rms_px':receipt['rms_px']})
            receipt['initial_all_landmark_rms_px']=initialization['rms_px'];receipt['visibility_registration']=registration
            view['camera']=receipt['camera'];view['landmarks']=_visible_landmarks(vertices,faces,anchors,detected[:468],view['camera'],anatomy['landmark_weights'],anatomy['contour'])
            view['detected_face_landmarks']=_persist_array(detected,root,image_id+'-detected-landmarks');view['camera_estimation']=receipt
        elif record.get('view_role'):
            view['camera']=_silhouette_camera(mask,record['view_role'],vertices,None);view['camera_from_silhouette_only']=True
        else:raise ValueError('A nonfacial portrait view needs a supplied view_role or calibrated camera')
        views.append(view);receipts.append({k:v for k,v in detection.items() if k not in {'landmarks','categories'}})
    if not any(v.get('landmarks') for v in views if v['role']!='heldout'):raise ValueError('Portrait reconstruction needs at least one detected training face')
    # Nonfacial back observations share the measured subject-framing gauge with
    # a facial view; a whole-body template crop must not dictate their scale.
    anchor_view=min((v for v in views if v.get('landmarks') and v['role']!='heldout'),key=lambda v:abs(np.asarray(v['camera']['world_to_camera'])[2,0]))
    if 'neck_extent_face_heights' not in args:
        observed_extent=_observed_bust_extent(anchor_view,vertices,anchors,anatomy['face_height_m'])
        if observed_extent is not None and observed_extent>anatomy['crop']['neck_extent_face_heights']:
            extended=load_anatomy(package,face_height_m=anatomy['face_height_m'],neck_extent_face_heights=observed_extent+.05)
            remap=np.searchsorted(extended['template_vertex_indices'],anatomy['template_vertex_indices'])
            for view in views:
                for point in view.get('landmarks',[]):point['vertex']=int(remap[point['vertex']])
            anatomy=extended;vertices=anatomy['vertices'];faces=anatomy['faces'];anchors=anatomy['landmark_vertices']
            anatomy['crop']['basis']='uncropped training silhouette lower extent in the anatomical camera gauge'
    ay,ax=np.nonzero(anchor_view['mask']);ac=anchor_view['camera'];span=(ay.max()-ay.min())/ac['fy']
    z_top=(ac['cy']-ay.min())/ac['fy'];z_bottom=z_top-span
    for view in views:
        if view.get('camera_from_silhouette_only'):
            _shared_silhouette_framing(view['camera'],view['mask'],vertices,span,z_top)
            view['framing_assumption']='training views depict the same vertical extent of the subject'
    timing['input_segmentation_and_cameras']=time.perf_counter()-stage;stage=time.perf_counter()
    return {'anatomy':anatomy,'views':views,'images':images,'categories':categories,
            'receipts':receipts,'detected_points':detected_points,'timing':timing}


def fit_portrait_observations(context,args):
    """Fit the registered cage; callers may retain this exact editable result."""
    anatomy=context['anatomy'];vertices=anatomy['vertices'];faces=anatomy['faces'];anchors=anatomy['landmark_vertices']
    views=context['views'];categories=context['categories'];timing=context['timing'];stage=time.perf_counter()
    fitting_views=[{**{k:v for k,v in view.items() if k!='depth'},'landmarks':copy.deepcopy(view.get('landmarks',[])),
        'silhouette_mode':'containment',
        'silhouette_weights':np.where(np.isin(labels,[2,3]),1.,.2),
        'silhouette_expand_mask':np.isin(labels,[2,3])} for view,labels in zip(views,categories)]
    from .reconstruction_surface import catmull_clark_operator
    cage_polygons,_=_anatomical_subdivision_polygons(anatomy)
    subdivision_operator,_=catmull_clark_operator(cage_polygons,len(vertices),levels=2)
    for view in fitting_views:
        for point in view['landmarks']:
            support=subdivision_operator.getrow(point['vertex'])
            point['support_vertices']=support.indices.tolist();point['support_weights']=support.data.tolist()
    # These are the positions the delivered refined mesh will actually carry.
    # Observed image coordinates and the normalized reference records stay
    # unchanged; only the geometric forward model of each constraint changes.
    fit=fit_anatomical_portrait(vertices,faces,fitting_views,iterations=int(args.get('fit_iterations',24)),
        rigidity=float(args.get('rigidity',65)),prior_weight=float(args.get('prior_weight',.2)),
        max_step_m=float(args.get('max_step_m',.012)),robust_px=float(args.get('robust_px',4.)),
        max_landmark_rms_px=float(args.get('criteria',{}).get('max_landmark_rms_px',5.)))
    coarse_fitted=fit['vertices']
    for view in views:
        if view['id'] in fit['camera_updates']:
            update=fit['camera_updates'][view['id']];view['camera']=copy.deepcopy(update['camera']);view['camera_estimation_after']=copy.deepcopy(update)
    timing['joint_anatomical_fit']=time.perf_counter()-stage;stage=time.perf_counter()
    context.update(fit=fit,coarse_fitted=coarse_fitted)
    return context


def build_portrait_detail_stage(context,args,root):
    """Grow the final detail from the current production support geometry."""
    root=Path(root);surface=context['surface'];parts=surface['parts'];anatomy=surface['anatomy'];fitted=surface['fitted']
    views=context['views'];images=context['images'];categories=context['categories'];detected_points=context['detected_points']
    timing=context['timing'];stage=time.perf_counter()
    anchors=anatomy['landmark_vertices']
    from .portrait_observations import prepare_appearance_observations
    appearance_sources=prepare_appearance_observations(views,images,categories,root=root,
        max_dimension=int(args.get('appearance_image_size',2048)))
    appearance_views=appearance_sources['views'];appearance_images=appearance_sources['images'];appearance_categories=appearance_sources['categories']
    appearance_points=[]
    for source_index,pixel_map in zip(appearance_sources['source_indices'],appearance_sources['pixel_maps']):
        points=detected_points[source_index]
        appearance_points.append(None if points is None else np.asarray(points,float)[:,:2]*pixel_map['scale_xy']+pixel_map['offset_xy'])
    from .portrait_detail import build_portrait_details,add_material_detail_maps
    detail=build_portrait_details(parts,anatomy=anatomy,fitted_vertices=fitted,views=appearance_views,
                                 images=appearance_images,categories=appearance_categories,detected_landmarks=appearance_points,
                                 options=args.get('detail_options'))
    timing['production_detail_geometry']=time.perf_counter()-stage;stage=time.perf_counter()
    output_parts={name:part for name,part in parts.items() if name not in detail['replace_parts']}
    output_parts.update(detail['parts'])
    context.update(appearance_sources=appearance_sources,detail=detail,output_parts=output_parts)
    return context


def complete_portrait_appearance(context,args,source,root,*,identity=None,started=None,authoring_overrides=None):
    """Bake and validate the current editable geometry using the original final checks."""
    from .reference import _asset,_persist_array,evaluate_reference
    from .meshes import write_ply
    from .reconstruction_appearance import appearance_context,fused_projective_texture
    from .portrait_detail import add_material_detail_maps
    root=Path(root);started=time.perf_counter() if started is None else started;stage=time.perf_counter()
    _,manifest=portrait_package(args.get('portrait_package'))
    surface=context['surface'];parts=surface['parts'];anatomy=surface['anatomy'];fitted=surface['fitted'];anchors=anatomy['landmark_vertices']
    face_envelope_receipt=surface['face_envelope_receipt'];offset=surface['offset'];views=context['views']
    fit=context['fit'];timing=context['timing'];receipts=context['receipts'];detail=context['detail'];output_parts=context['output_parts']
    appearance_sources=context['appearance_sources'];appearance_views=appearance_sources['views'];appearance_images=appearance_sources['images'];appearance_categories=appearance_sources['categories']
    appearance=appearance_context(parts,appearance_views,appearance_images,appearance_categories)
    entity_id=args.get('entity_id','reconstructed_portrait');geometry_parts=[];materials={};artifacts=[];part_reports={};anatomy_vertex_map=None
    for name,part in output_parts.items():
        category=1 if name.startswith('hair') else 4 if name.startswith('clothing') else 5 if name=='accessories' else 3
        samples=[im[(labels==category)&view['mask']] for view,im,labels in zip(appearance_views,appearance_images,appearance_categories)]
        samples=[x for x in samples if len(x)];default_color=tuple(np.median(np.concatenate(samples),axis=0).astype(int)) if samples else (130,100,85)
        # A visible surface can only inherit pixels of its own material class.
        # A small boundary registration margin is handled by the sampler; it
        # must not allow a rear-view ear to paint a second ear onto hair or let
        # a low-confidence collar observation paint a stripe onto bare skin.
        allowed=(1,) if name.startswith('hair') else (4,) if name.startswith('clothing') else (5,) if name=='accessories' else (2,3)
        if part.get('appearance_mode')=='detail_source_pixels':
            rgb=part['texture_rgb'];texture_key=hashlib.sha256(np.ascontiguousarray(rgb).tobytes()).hexdigest()
            texture_path=root/'textures'/'portrait_detail'/(entity_id+'-'+name+'-'+texture_key[:20]+'.png')
            texture_path.parent.mkdir(parents=True,exist_ok=True)
            if not texture_path.exists():Image.fromarray(rgb).save(texture_path)
            tex={key:part[key] for key in ('vertices','faces','uv','normals')}
            tex.update(texture=_asset(texture_path,root),appearance={'method':part['method'],
                       'source_pixels_preserved':True,'material_prior':part.get('material_kind')})
        else:
            tex=fused_projective_texture(part['vertices'],part['faces'],appearance_views,appearance_images,root,entity_id+'-'+name,
                                        context=appearance,allowed_labels=allowed,default_color=default_color,normals_override=part.get('normals'))
        path=root/'geometry'/'reference'/(name+'-'+digest({'v':tex['vertices'].tolist(),'f':tex['faces'].tolist(),'uv':tex['uv'].tolist()})[:24]+'.ply')
        if not path.exists():write_ply(path,tex['vertices'],tex['faces'],normals=tex['normals'],uv=tex['uv'])
        mid=entity_id+'_'+name;materials[mid]={'id':mid,'name':name.replace('_',' ').title(),'type':'principled',
            'base_color':[1,1,1],'roughness':.58 if not name.startswith('eye') else .13,'metallic':0,'ior':1.45,
            'clearcoat':0,'anisotropic':0,'sheen':0,'opacity':1,'transmission':0,'textures':{'base_color':tex['texture']},'fields':{},
            'native':{'two_sided':not name.startswith('eye')}}
        materials[mid].update(copy.deepcopy(part.get('material',{})))
        material_kind=part.get('material_kind', 'hair' if name.startswith('hair') else
                               'clothing' if name.startswith('clothing') else
                               'eye' if name.startswith('eye') else 'accessories' if name=='accessories' else 'skin')
        detail_maps=add_material_detail_maps(tex['texture'],root=root,kind=material_kind,prefix=entity_id+'-'+name,
                                            chart_regions=tex.get('material_chart_regions'))
        materials[mid]['textures'].update(detail_maps['textures'])
        artifacts.extend(detail_maps['artifacts'])
        tex['appearance']['material_detail']=detail_maps['report']
        if name in {'anatomy','hair','clothing'}:
            support_vertices=np.ascontiguousarray(part['vertices'],dtype=np.float64)
            support_faces=np.ascontiguousarray(part['faces'],dtype=np.int64)
            from .portrait_detail import _array_identity
            support_identity=_array_identity(support_vertices)+':'+_array_identity(support_faces)
            support_path=root/'geometry'/'reference'/(name+'-support-'+hashlib.sha256(support_identity.encode('ascii')).hexdigest()[:24]+'.npz')
            if not support_path.exists():np.savez_compressed(support_path,vertices=support_vertices,faces=support_faces)
            support_asset=_asset(support_path,root)
            tex['appearance']['detail_support']={**support_asset,'identity':support_identity}
            artifacts.append(support_asset)
            if name=='anatomy':
                reference_arrays={'vertices':np.asarray(anatomy['vertices'],np.float64),
                    'exterior_faces':np.asarray(anatomy['faces'][anatomy['socket_face_labels']==0],np.int64),
                    'landmark_vertices':np.asarray(anatomy['landmark_vertices'],np.int64),
                    'source_vertex_ids':np.asarray(anatomy['template_vertex_indices'],np.int64),
                    'face_height_m':np.asarray(anatomy['face_height_m'],np.float64),
                    'neck_extent_face_heights':np.asarray(anatomy['crop']['neck_extent_face_heights'],np.float64),
                    'subdivision_levels':np.asarray(anatomy['subdivision']['levels'],np.int64),
                    'template_sha256':np.asarray(anatomy['template_sha256'])}
                reference_hash=hashlib.sha256()
                for key,value in sorted(reference_arrays.items()):
                    reference_hash.update(key.encode('ascii'));reference_hash.update(_array_identity(value).encode('ascii'))
                reference_path=root/'geometry'/'reference'/('anatomy-canonical-'+reference_hash.hexdigest()[:24]+'.npz')
                if not reference_path.exists():np.savez_compressed(reference_path,**reference_arrays)
                reference_asset=_asset(reference_path,root)
                tex['appearance']['anatomical_reference']={**reference_asset,
                    'scope':'complete canonical exterior topology excluding socket bags intentionally opened for the eyeballs',
                    'source_template_sha256':anatomy['template_sha256']}
                artifacts.append(reference_asset)
        if part.get('attachment') is not None:
            attachment=part['attachment'];attachment_hash=hashlib.sha256()
            for key,value in sorted(attachment.items()):
                array=np.ascontiguousarray(value)
                attachment_hash.update(key.encode('utf-8'))
                attachment_hash.update(str((array.dtype.str,array.shape)).encode('ascii'))
                attachment_hash.update(array.tobytes())
            attachment_path=root/'geometry'/'reference'/(name+'-attachment-'+attachment_hash.hexdigest()[:24]+'.npz')
            if not attachment_path.exists():np.savez_compressed(attachment_path,**attachment)
            tex['appearance']['surface_attachment']=_asset(attachment_path,root)
            artifacts.append(_asset(attachment_path,root))
        if part.get('anatomical_layer_contact') is not None:
            binding=part['anatomical_layer_contact'];binding_hash=hashlib.sha256()
            for key,value in sorted(binding.items()):
                binding_hash.update(key.encode('ascii'));binding_hash.update(_array_identity(value).encode('ascii'))
            binding_path=root/'geometry'/'reference'/(name+'-anatomical-contact-'+binding_hash.hexdigest()[:24]+'.npz')
            if not binding_path.exists():np.savez_compressed(binding_path,**binding)
            tex['appearance']['anatomical_layer_contact']=_asset(binding_path,root)
            artifacts.append(_asset(binding_path,root))
        geometry_parts.append({'id':name,'name':name,'path':os.path.relpath(path,root),'material':mid,
            'bounds':[tex['vertices'].min(0).tolist(),tex['vertices'].max(0).tolist()],
            'authoring':{'type':'semantic_portrait','method':part['method'],'appearance':tex['appearance']}})
        artifacts.extend([_asset(path,root),tex['texture']]);part_reports[name]={'vertices':len(tex['vertices']),'triangles':len(tex['faces']),**tex['appearance']}
        if name=='anatomy':
            anatomy_vertex_map={int(part['original_vertices'][k]):v for k,v in tex['original_first'].items()}
            if not set(map(int,anchors)).issubset(anatomy_vertex_map):
                raise ValueError('Photo atlas removed a semantic anchor from delivered anatomical geometry')
            mapped=np.asarray([anatomy_vertex_map[int(index)] for index in anchors],int)
            error=np.linalg.norm(tex['vertices'][mapped]-fitted[anchors],axis=1)
            if np.max(error)>1e-12:raise ValueError('Photo atlas rebound a semantic anchor to a different anatomical position')
            tex['appearance']['semantic_anchor_binding']={'landmarks':len(anchors),
                'unique_source_vertices':len(np.unique(anchors)),'delivered_position_max_error_m':float(error.max()),
                'geometry_stage':'actual photo-atlas vertices after eye opening; not control-cage coordinates'}
            part_reports[name]['semantic_anchor_binding']=copy.deepcopy(tex['appearance']['semantic_anchor_binding'])
    timing['editable_parts_and_photo_materials']=time.perf_counter()-stage
    normalized=[]
    for view in views:
        view=copy.deepcopy(view);view['mask']=_persist_array(view['mask'],root,view['id']+'-mask')
        for point in view.get('landmarks',[]):point['vertex']=int(anatomy_vertex_map[point['vertex']]);point['entity_id']=entity_id;point['part_id']='anatomy'
        normalized.append(view)
        artifacts.extend(value for value in view.values() if isinstance(value,dict) and value.get('path') and value.get('sha256'))
    entity={'id':entity_id,'name':'Reconstructed portrait','kind':'mesh','visible':True,'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],
        'parent':None,'material':entity_id+'_anatomy','params':{},'tags':['portrait','image_reconstruction'],
        'geometry':{'parts':geometry_parts,'render_parts':True,'authoring':{'type':'semantic_portrait','model_package':digest(manifest),
        'production_detail':detail['report'],
        'appearance_observations':appearance_sources['receipt'],
        'semantic_landmarks':{'face_'+str(i):{'part_id':'anatomy','vertex':int(anatomy_vertex_map[int(vertex)]),'evidence':'anatomical correspondence; visible observations recorded per reference view'}
                              for i,vertex in enumerate(anchors) if int(vertex) in anatomy_vertex_map},
        'scale_status':'assumed_anatomical_face_height','input_images':[v['original_image'] for v in normalized],
        'observed':'source image pixels and automatically detected landmarks/silhouettes',
        'inferred':'camera calibration, metric gauge, hidden anatomy, eyeball shape, hair/clothing envelope and image-occluded surfaces'}}}
    config={'schema':'imaginery.reference.v1','targets':[entity_id],'views':normalized,'criteria':copy.deepcopy(args.get('criteria',{})),
            'assumptions':[{'assumed_face_height_m':anatomy['face_height_m'],'camera':'weak perspective estimated from generic anatomy',
                            'hidden_surfaces':'anatomical template or shared silhouette-volume prior','surface_prior_max_offset_m':offset,
                            'appearance':'photo capture illumination retained'}],'fit_options':{}}
    target=np.mean(fitted,axis=0);preview={**copy.deepcopy(source['camera']),'position':[float(target[0]),float(target[1]-.85),float(target[2]+.015)],
               'target':target.tolist(),'fov':28,'near_clip':.001,'focus_distance':.85}
    result={'entity_id':entity_id,'provider':'semantic_portrait','parts':part_reports,'detectors':receipts,
            'face_envelope':face_envelope_receipt,
            'production_detail':detail['report'],
            'appearance_observations':appearance_sources['receipt'],
            'anatomical_crop':anatomy['crop'],
            'anatomical_eye_correspondence':anatomy['eye_correspondence'],
            'joint_fit':{k:v for k,v in fit.items() if k not in {'vertices','faces'}},'timings_seconds':timing,
            'cache_hit':False,'elapsed_seconds':time.perf_counter()-started,'independent_editable_3d':True,
            'scale_status':'assumed_anatomical_face_height','goal_status':'reconstructed_with_measured_residuals_and_explicit_hidden_surface_priors'}
    payload={'identity':identity,'entity':entity,'materials':materials,'reference_pipeline':config,'preview_camera':preview,
             'references':[{'id':'portrait-'+v['id'],**v['original_image']} for v in normalized],
             'artifacts':artifacts,'result':result}
    proposal=_merge_portrait_payload(payload,source,args)
    if authoring_overrides:
        delivered=next(e for e in proposal['entities'] if e['id']==entity_id)
        forbidden={'id','kind','geometry','params','position','rotation','scale','parent'}
        if set(authoring_overrides.get('entity',{}))&forbidden:
            raise ValueError('Portrait authored metadata cannot replace produced geometry')
        delivered.update(copy.deepcopy(authoring_overrides.get('entity',{})))
        for part in delivered['geometry']['parts']:
            if part['id'] in authoring_overrides.get('part_materials',{}):
                material=authoring_overrides['part_materials'][part['id']]
                if material is not None and material not in proposal['materials']:
                    raise ValueError('Authored portrait material is missing at appearance publication')
                part['material']=material
        payload['entity']=copy.deepcopy(delivered)
        result['authoring_overrides']=copy.deepcopy(authoring_overrides)
    evaluation=evaluate_reference(proposal,root);result['evaluation']=evaluation;result['elapsed_seconds']=time.perf_counter()-started
    payload['result']=result
    return {'source':proposal,'result':result,'payload':payload}


def reconstruct_portrait(args,source,root,*,detections=None):
    from .reference import _resolve,_asset,_array,_persist_array,_write_mesh_entity,_sha,evaluate_reference
    from .reconstruction_images import foreground_mask,visual_hull
    from .meshes import write_ply
    root=Path(root);started=time.perf_counter();package,manifest=portrait_package(args.get('portrait_package'))
    records=[{'path':v} if isinstance(v,str) else copy.deepcopy(v) for v in args['images']]
    input_identity=[]
    for record in records:
        item={'record':record,'sha256':_sha(_resolve(record['path'],root))}
        mask=record.get('mask')
        if isinstance(mask,(str,dict)):
            item['mask_sha256']=_sha(_resolve(mask['path'] if isinstance(mask,dict) else mask,root))
        input_identity.append(item)
    identity={'images':input_identity,
              'options':{k:v for k,v in args.items() if k not in {'replace','cancel_path','images'}},
              'implementation':{name:_sha(Path(__file__).with_name(name)) for name in ('reconstruction_portrait.py','reconstruction_appearance.py','reconstruction_surface.py','portrait_detail.py','portrait_body_contact.py','portrait_observations.py','reconstruction.py','reconstruction_images.py','reference.py')},'model_package':digest(manifest)}
    folder=root/'history'/'portrait'/digest(identity);cache=folder/'reconstruction.json'
    if cache.is_file():
        payload=json.loads(cache.read_text())
        if payload['identity']==identity and all(_resolve(r['path'],root).is_file() and _sha(_resolve(r['path'],root))==r['sha256'] for r in payload['artifacts']):
            proposal=_merge_portrait_payload(payload,source,args);result=copy.deepcopy(payload['result']);result['cache_hit']=True;result['elapsed_seconds']=time.perf_counter()-started
            return {'source':proposal,'result':result}
    context=prepare_portrait_observations(args,root,folder,detections=detections)
    context=fit_portrait_observations(context,args)
    stage=time.perf_counter()
    surface=prepare_portrait_surfaces(context['anatomy'],context['coarse_fitted'],context['views'],context['categories'],options=args)
    context['surface']=finish_portrait_contacts(surface)
    context['timing']['semantic_hair_clothing_volume']=time.perf_counter()-stage
    context=build_portrait_detail_stage(context,args,root)
    response=complete_portrait_appearance(context,args,source,root,identity=identity,started=started)
    atomic_json(cache,response['payload'])
    return {'source':response['source'],'result':response['result']}
