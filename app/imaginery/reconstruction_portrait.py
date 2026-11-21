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
from scipy.optimize import least_squares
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


def load_anatomy(package=None,*,face_height_m=.14605,neck_extent_face_heights=.8):
    """Crop a generic template by semantic face proportions, retaining head and chest."""
    package,manifest=portrait_package(package);mapping=json.loads((package/'face_map.json').read_text())
    vertices=[];faces=[];group='';groups={}
    for line in (package/'makehuman_base.obj').read_text().splitlines():
        fields=line.split()
        if not fields:continue
        if fields[0]=='v':vertices.append([float(x) for x in fields[1:4]])
        elif fields[0]=='g':group=fields[1];groups.setdefault(group,[])
        elif fields[0]=='f':
            ids=[int(x.split('/')[0])-1 for x in fields[1:]];groups[group].extend(ids)
            if group=='body':faces.extend([[ids[0],ids[i],ids[i+1]] for i in range(1,len(ids)-1)])
    raw=np.asarray(vertices)*.1;faces=np.asarray(faces,int);anchor=np.array(mapping['vertex'],int)
    height=raw[anchor[10],1]-raw[anchor[152],1]
    if not .05<=float(face_height_m)<=.4:raise ValueError('Assumed face height must lie between 50 and 400 mm')
    scale=float(face_height_m)/height
    origin=np.mean(raw[anchor[[33,133,263,362]]],axis=0)
    transformed=(raw-origin)*scale
    vertices=transformed[:,[0,2,1]]*np.array([1,-1,1])
    bottom=vertices[anchor[152],2]-float(neck_extent_face_heights)*face_height_m
    faces=faces[np.min(vertices[faces,2],axis=1)>=bottom]
    used=np.unique(faces);inverse=np.full(len(vertices),-1,int);inverse[used]=np.arange(len(used))
    eyes=[]
    for name in ('joint-l-eye','joint-r-eye'):
        eyes.append(vertices[np.unique(groups[name])].mean(0))
    return {'vertices':vertices[used],'faces':inverse[faces],
            'landmark_vertices':inverse[anchor],'landmark_weights':np.asarray(mapping['weight']),
            'contour':np.asarray(mapping['contour'],bool),'eye_centres':np.asarray(eyes),
            'face_height_m':float(face_height_m),'scale_status':'assumed_anatomical_face_height',
            'template_sha256':manifest['files']['makehuman_base.obj']['sha256'],'license':'CC0-1.0',
            'crop':{'bottom_z_m':float(bottom),'neck_extent_face_heights':float(neck_extent_face_heights)}}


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
    return ndimage.binary_fill_holes(np.isin(seed,[cv2.GC_FGD,cv2.GC_PR_FGD]))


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


def _visible_landmarks(vertices,faces,anchors,observed,camera,weights,contour):
    import trimesh
    mesh=trimesh.Trimesh(vertices=vertices,faces=faces,process=False);normals=np.asarray(mesh.vertex_normals)
    direction=-np.asarray(camera['world_to_camera'])[2,:3]
    facing=normals[anchors]@direction
    records=[]
    # Side-view far-side points are predictions through an occluder. They must
    # not become measured surface constraints simply because the model emits 478.
    for index,(anchor,xy,confidence,normal_dot) in enumerate(zip(anchors,observed,weights,facing)):
        if anchor<0 or normal_dot<-.05:continue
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


def _semantic_hull_parts(hull,views,categories,face_height,chin_z):
    """Assign volume surfaces using multi-view semantic evidence and visible sides."""
    import trimesh
    v,f=hull['vertices'],hull['faces'];mesh=trimesh.Trimesh(v,f,process=False)
    centres=v[f].mean(1);normals=np.asarray(mesh.face_normals);votes=np.zeros((len(f),6));observed=np.zeros(len(f),bool)
    for view,labels in zip(views,categories):
        if view.get('role')=='heldout':continue
        labels=np.asarray(labels).squeeze()
        xy,z=project_points(centres,view['camera']);x,y=np.rint(xy).astype(int).T
        valid=(x>=0)&(x<labels.shape[1])&(y>=0)&(y<labels.shape[0])&(z>view['camera']['near_m'])
        measured=valid.copy();edges=view.get('cropped_edges',{})
        if any(edges.values()):
            valid|=(z>view['camera']['near_m'])&((x>=0)|bool(edges.get('left')))&((x<labels.shape[1])|bool(edges.get('right')))&((y>=0)|bool(edges.get('top')))&((y<labels.shape[0])|bool(edges.get('bottom')))
            x=np.clip(x,1,labels.shape[1]-2);y=np.clip(y,1,labels.shape[0]-2)
            valid&=view['mask'][y,x]
        facing=np.maximum(0,normals@(-np.asarray(view['camera']['world_to_camera'])[2,:3]))
        selected=np.flatnonzero(valid&(facing>.08));votes[selected,labels[y[selected],x[selected]]]+=facing[selected];observed[selected]|=measured[selected]
    semantic=np.argmax(votes,axis=1)
    known=(votes[:,1:].sum(axis=1)>0)&observed
    unknown=~known
    if known.any() and unknown.any():
        nearest=cKDTree(centres[known]).query(centres[unknown])[1]
        semantic[unknown]=semantic[known][nearest]
    # Predictions below the chin that a segmenter calls background remain body
    # envelope priors; they are never silently counted as detected clothing.
    parts={}
    # The shared envelope remains complete: face/skin/background-unknown regions
    # become one skin support rather than holes between separately classified parts.
    semantic[(semantic==1)&(centres[:,2]<=chin_z+face_height*.2)]=3
    semantic[(semantic==4)&(centres[:,2]>=chin_z+face_height*.25)]=3
    for label,name in ((1,'hair'),(4,'clothing'),(5,'accessories'),(-1,'skin_envelope')):
        selected=~np.isin(semantic,[1,4,5]) if label==-1 else semantic==label
        if selected.sum()<4:continue
        used=np.unique(f[selected]);remap=np.full(len(v),-1,int);remap[used]=np.arange(len(used))
        parts[name]={'vertices':v[used],'faces':remap[f[selected]],'observed_triangles':int(np.count_nonzero(observed&selected)),
                     'inferred_from_cropped_edge_triangles':int(np.count_nonzero(~observed&selected)),
                     'method':'shared 3D silhouette envelope, multiclass image segmentation and facing-weighted assignment'}
    return parts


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


def _merge_portrait_payload(payload,source,args):
    from .reference import _replace_or_add
    proposal=_replace_or_add(source,payload['entity'],args)
    proposal['materials'].update(copy.deepcopy(payload['materials']))
    proposal['reference_pipeline']=copy.deepcopy(payload['reference_pipeline'])
    refs={r['id']:r for r in proposal.get('references',[]) if 'id' in r}
    refs.update({r['id']:copy.deepcopy(r) for r in payload['references']});proposal['references']=list(refs.values())
    if args.get('set_camera',True):proposal['camera']=copy.deepcopy(payload['preview_camera'])
    return proposal


def reconstruct_portrait(args,source,root,*,detections=None):
    from .reference import _resolve,_asset,_persist_array,_write_mesh_entity,_sha,evaluate_reference
    from .reconstruction_images import foreground_mask,visual_hull
    from .meshes import write_ply
    root=Path(root);started=time.perf_counter();package,manifest=portrait_package(args.get('portrait_package'))
    records=[{'path':v} if isinstance(v,str) else copy.deepcopy(v) for v in args['images']]
    identity={'images':[{'record':r,'sha256':_sha(_resolve(r['path'],root))} for r in records],
              'options':{k:v for k,v in args.items() if k not in {'replace','cancel_path','images'}},
              'implementation':{name:_sha(Path(__file__).with_name(name)) for name in ('reconstruction_portrait.py','reconstruction.py','reconstruction_images.py','reference.py')},'model_package':digest(manifest)}
    folder=root/'history'/'portrait'/digest(identity);cache=folder/'reconstruction.json'
    if cache.is_file():
        payload=json.loads(cache.read_text())
        if payload['identity']==identity and all(_resolve(r['path'],root).is_file() and _sha(_resolve(r['path'],root))==r['sha256'] for r in payload['artifacts']):
            proposal=_merge_portrait_payload(payload,source,args);result=copy.deepcopy(payload['result']);result['cache_hit']=True;result['elapsed_seconds']=time.perf_counter()-started
            return {'source':proposal,'result':result}
    folder.mkdir(parents=True,exist_ok=True);anatomy=load_anatomy(package,face_height_m=args.get('assumed_face_height_m',.14605),neck_extent_face_heights=args.get('neck_extent_face_heights',.8))
    vertices=anatomy['vertices'];faces=anatomy['faces'];anchors=anatomy['landmark_vertices'];views=[];images=[];categories=[];masks=[];receipts=[]
    timing={};stage=time.perf_counter();max_dimension=int(args.get('working_image_size',960))
    for index,record in enumerate(records):
        path=_resolve(record['path'],root);image=Image.open(path).convert('RGB');original_size=image.size
        if max(image.size)>max_dimension:image.thumbnail((max_dimension,max_dimension),Image.Resampling.LANCZOS)
        rgb=np.asarray(image);image_id=record.get('id','view_'+str(index));work_path=folder/(image_id+'-working.png');image.save(work_path)
        detection=detect_portrait(rgb,package,face_index=record.get('face_index')) if detections is None else detections[index]
        labels=detection['categories'];mask=portrait_foreground_mask(rgb,labels,detection['landmarks'])
        categories.append(labels);masks.append(mask);images.append(rgb)
        detected=detection['landmarks'];view={'id':image_id,'role':record.get('role','fit'),'image':_asset(work_path,root),'mask':mask,
              'original_image':_asset(path,root),'original_size':list(original_size),'working_scale':[image.width/original_size[0],image.height/original_size[1]],
              'semantic_labels':_persist_array(labels,root,image_id+'-semantic')}
        view['mask_producer']='MediaPipe multiclass foreground refined by colour-boundary GrabCut; automatically estimated observation'
        view['cropped_edges']={'top':bool(mask[1:3].any()),'bottom':bool(mask[-3:-1].any()),
                               'left':bool(mask[:,1:3].any()),'right':bool(mask[:,-3:-1].any())}
        view['crop_semantics']='image-edge foreground continues into an unobserved region; bounded anatomical completion is a prior'
        if detected is not None:
            receipt=fit_portrait_camera(vertices[anchors],detected[:468],image.width,image.height,view_role=record.get('view_role'))
            view['camera']=receipt['camera'];view['landmarks']=_visible_landmarks(vertices,faces,anchors,detected[:468],view['camera'],anatomy['landmark_weights'],anatomy['contour'])
            view['detected_face_landmarks']=_persist_array(detected,root,image_id+'-detected-landmarks');view['camera_estimation']=receipt
        elif record.get('camera'):
            camera=copy.deepcopy(record['camera'])
            camera.update(width=image.width,height=image.height)
            for k in ('fx','cx'):camera[k]*=image.width/original_size[0]
            for k in ('fy','cy'):camera[k]*=image.height/original_size[1]
            view['camera']=camera_model(camera)
        elif record.get('view_role'):
            view['camera']=_silhouette_camera(mask,record['view_role'],vertices,None);view['camera_from_silhouette_only']=True
        else:raise ValueError('A nonfacial portrait view needs a supplied view_role or calibrated camera')
        views.append(view);receipts.append({k:v for k,v in detection.items() if k not in {'landmarks','categories'}})
    if not any(v.get('landmarks') for v in views if v['role']!='heldout'):raise ValueError('Portrait reconstruction needs at least one detected training face')
    # Nonfacial back observations share the measured subject-framing gauge with
    # a facial view; a whole-body template crop must not dictate their scale.
    anchor_view=min((v for v in views if v.get('landmarks') and v['role']!='heldout'),key=lambda v:abs(np.asarray(v['camera']['world_to_camera'])[2,0]))
    ay,ax=np.nonzero(anchor_view['mask']);ac=anchor_view['camera'];span=(ay.max()-ay.min())/ac['fy']
    z_top=(ac['cy']-ay.min())/ac['fy'];z_bottom=z_top-span
    for view in views:
        if view.get('camera_from_silhouette_only'):
            yy,xx=np.nonzero(view['mask']);scale=(yy.max()-yy.min())/max(span,.001);c=view['camera']
            c['fx']=c['fy']=float(scale);c['cx']=float((xx.min()+xx.max())/2);c['cy']=float(yy.min()+z_top*scale)
            c['calibration']='supplied_view_role_and_shared_subject_framing';view['framing_assumption']='training views depict the same vertical extent of the subject'
    timing['input_segmentation_and_cameras']=time.perf_counter()-stage;stage=time.perf_counter()
    fitting_views=[{**{k:v for k,v in view.items() if k!='depth'},'silhouette_mode':'containment','silhouette_weight':.2} for view in views]
    fit=fit_mesh_multiview(vertices,faces,fitting_views,iterations=int(args.get('fit_iterations',8)),
        rigidity=float(args.get('rigidity',65)),prior_weight=float(args.get('prior_weight',.2)),
        max_step_m=float(args.get('max_step_m',.012)),robust_px=float(args.get('robust_px',4.)))
    fitted=fit['vertices'];timing['joint_anatomical_fit']=time.perf_counter()-stage;stage=time.perf_counter()
    # Refit camera only from the fitted anatomy. A held-out camera can be
    # registered to its own detections, but its image never alters the mesh.
    for view in views:
        if view.get('landmarks'):
            points=np.array([fitted[p['vertex']] for p in view['landmarks']]);observed=np.array([p['xy'] for p in view['landmarks']])
            receipt=fit_portrait_camera(points,observed,view['camera']['width'],view['camera']['height'],initial=view['camera'])
            view['camera']=receipt['camera'];view['camera_estimation_after']=receipt
    # All visible silhouettes intersect one shared volume. It is used for
    # separate hair and clothing surfaces, never as an anatomical face substitute.
    extent=np.ptp(fitted,axis=0);bounds=np.stack([fitted.min(0),fitted.max(0)])
    bounds[0]-=np.array([.15,.2,.05])*anatomy['face_height_m'];bounds[1]+=np.array([.15,.2,.4])*anatomy['face_height_m']
    training=[v for v in views if v['role']!='heldout']
    import trimesh
    anatomical_mesh=trimesh.Trimesh(fitted,faces,process=False)
    offset=float(args.get('surface_prior_offset_m',anatomy['face_height_m']*.18))
    hull=visual_hull(training,bounds,resolution=int(args.get('resolution',80)),
        shape_prior={'vertices':fitted,'normals':np.asarray(anatomical_mesh.vertex_normals),'max_offset_m':offset})
    smoothed=trimesh.Trimesh(hull['vertices'],hull['faces'],process=False)
    trimesh.smoothing.filter_taubin(smoothed,lamb=.4,nu=.42,iterations=6)
    hull['smoothing_max_displacement_m']=float(np.linalg.norm(smoothed.vertices-hull['vertices'],axis=1).max())
    hull['vertices']=np.asarray(smoothed.vertices)
    facial_faces,face_envelope_receipt=_anatomical_face_on_envelope(hull,fitted,faces,views)
    parts=_semantic_hull_parts(hull,views,categories,anatomy['face_height_m'],float(fitted[anchors[152],2]))
    timing['semantic_hair_clothing_volume']=time.perf_counter()-stage;stage=time.perf_counter()
    parts={'anatomy':{'vertices':fitted,'faces':facial_faces,'method':'joint landmark deformation of CC0 anatomical face on fitted closed bust envelope'},**parts}
    # Eyeballs are independent editable surfaces anchored to template eye joints.
    for eye_index,landmark_ids in enumerate(([33,133,159,145],[263,362,386,374])):
        rim=fitted[anchors[landmark_ids]];radius=float(np.linalg.norm(rim[0]-rim[1])*.53)
        centre=rim.mean(0);centre[1]+=radius*.78
        sphere=trimesh.creation.uv_sphere(radius=radius,count=[24,24]);ev=np.asarray(sphere.vertices)+centre
        parts['eye_'+str(eye_index)]={'vertices':ev,'faces':np.asarray(sphere.faces),'method':'anatomical spherical prior anchored to fitted eye joint','radius_m':radius}
    entity_id=args.get('entity_id','reconstructed_portrait');geometry_parts=[];materials={};artifacts=[];part_reports={};anatomy_vertex_map=None
    for name,part in parts.items():
        category=1 if name.startswith('hair') else 4 if name.startswith('clothing') else 5 if name=='accessories' else 3
        samples=[im[(labels==category)&view['mask']] for view,im,labels in zip(views,images,categories) if view['role']!='heldout']
        samples=[x for x in samples if len(x)];default_color=tuple(np.median(np.concatenate(samples),axis=0).astype(int)) if samples else (130,100,85)
        tex=_projective_texture(part['vertices'],part['faces'],views,images,root,entity_id+'-'+name,default_color=default_color)
        path=root/'geometry'/'reference'/(name+'-'+digest({'v':tex['vertices'].tolist(),'f':tex['faces'].tolist(),'uv':tex['uv'].tolist()})[:24]+'.ply')
        if not path.exists():write_ply(path,tex['vertices'],tex['faces'],normals=tex['normals'],uv=tex['uv'])
        mid=entity_id+'_'+name;materials[mid]={'id':mid,'name':name.replace('_',' ').title(),'type':'principled',
            'base_color':[1,1,1],'roughness':.58 if not name.startswith('eye') else .13,'metallic':0,'ior':1.45,
            'clearcoat':0,'anisotropic':0,'sheen':0,'opacity':1,'transmission':0,'textures':{'base_color':tex['texture']},'fields':{},
            'native':{'two_sided':not name.startswith('eye')}}
        geometry_parts.append({'id':name,'name':name,'path':os.path.relpath(path,root),'material':mid,
            'bounds':[tex['vertices'].min(0).tolist(),tex['vertices'].max(0).tolist()],
            'authoring':{'type':'semantic_portrait','method':part['method'],'appearance':tex['appearance']}})
        artifacts.extend([_asset(path,root),tex['texture']]);part_reports[name]={'vertices':len(tex['vertices']),'triangles':len(tex['faces']),**tex['appearance']}
        if name=='anatomy':anatomy_vertex_map=tex['original_first']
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
            'joint_fit':{k:v for k,v in fit.items() if k not in {'vertices','faces'}},'timings_seconds':timing,
            'cache_hit':False,'elapsed_seconds':time.perf_counter()-started,'independent_editable_3d':True,
            'scale_status':'assumed_anatomical_face_height','goal_status':'reconstructed_with_measured_residuals_and_explicit_hidden_surface_priors'}
    payload={'identity':identity,'entity':entity,'materials':materials,'reference_pipeline':config,'preview_camera':preview,
             'references':[{'id':'portrait-'+v['id'],**v['original_image']} for v in normalized],
             'artifacts':artifacts,'result':result}
    proposal=_merge_portrait_payload(payload,source,args)
    evaluation=evaluate_reference(proposal,root);result['evaluation']=evaluation;result['elapsed_seconds']=time.perf_counter()-started
    payload['result']=result;atomic_json(cache,payload)
    return {'source':proposal,'result':result}
