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


def _semantic_hull_parts(hull,views,categories,face_height,chin_z,locked_skin_vertices=()):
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
        rendered=rasterize_mesh(v,f,view['camera']);visible=np.zeros(len(f),bool);inside=(x>=0)&(x<labels.shape[1])&(y>=0)&(y<labels.shape[0])
        visible[inside]=np.abs(rendered['depth'][y[inside],x[inside]]-z[inside])<max(.0015,2.2/view['camera']['fx'])
        selected=np.flatnonzero(valid&visible&(facing>.08));votes[selected,labels[y[selected],x[selected]]]+=facing[selected]**3;observed[selected]|=measured[selected]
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
    if len(locked_skin_vertices):semantic[np.isin(f,np.asarray(locked_skin_vertices,int)).any(axis=1)]=3
    for label,name in ((1,'hair'),(4,'clothing'),(5,'accessories'),(-1,'skin_envelope')):
        selected=~np.isin(semantic,[1,4,5]) if label==-1 else semantic==label
        if not selected.any():continue
        used=np.unique(f[selected]);remap=np.full(len(v),-1,int);remap[used]=np.arange(len(used))
        parts[name]={'vertices':v[used],'faces':remap[f[selected]],'normals':np.asarray(mesh.vertex_normals)[used],
                     'original_vertices':used,'observed_triangles':int(np.count_nonzero(observed&selected)),
                     'inferred_from_cropped_edge_triangles':int(np.count_nonzero(~observed&selected)),
                     'method':'shared 3D silhouette envelope, multiclass image segmentation and facing-weighted assignment'}
    return parts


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
        'original_semantic_vertex_indices_preserved':True,'protected_vertices':int(protected.sum())}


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
              'implementation':{name:_sha(Path(__file__).with_name(name)) for name in ('reconstruction_portrait.py','reconstruction_appearance.py','reconstruction_surface.py','reconstruction.py','reconstruction_images.py','reference.py')},'model_package':digest(manifest)}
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
        labels=detection['categories']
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
        max_step_m=float(args.get('max_step_m',.012)),robust_px=float(args.get('robust_px',4.)),
        prevent_self_intersection=True)
    fitted=fit['vertices'];timing['joint_anatomical_fit']=time.perf_counter()-stage;stage=time.perf_counter()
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
    anatomical_mesh=trimesh.Trimesh(fitted,faces,process=False)
    offset=float(args.get('surface_prior_offset_m',anatomy['face_height_m']*.18))
    hull=visual_hull(training,bounds,resolution=int(args.get('resolution',80)),
        shape_prior={'vertices':fitted,'faces':faces,'normals':np.asarray(anatomical_mesh.vertex_normals),'max_offset_m':offset})
    smoothed=trimesh.Trimesh(hull['vertices'],hull['faces'],process=False)
    trimesh.smoothing.filter_taubin(smoothed,lamb=.4,nu=.42,iterations=6)
    hull['smoothing_max_displacement_m']=float(np.linalg.norm(smoothed.vertices-hull['vertices'],axis=1).max())
    hull['vertices']=np.asarray(smoothed.vertices)
    # A garment envelope has different topology and curvature from bare-neck
    # support. Pushing a small set of body-template vertices along their normals
    # made collar spikes even when every triangle kept its original orientation.
    # Cut the measured outer surface, insert the intact fitted face, and join the
    # two actual edge rings. There is one continuous surface and no face backing.
    from .reconstruction_surface import graft_projected_surface,nonadjacent_intersections
    continuous,faces,face_envelope_receipt=graft_projected_surface(hull['vertices'],hull['faces'],
        fitted,faces,anchors,anchor_view['camera'],detail_scale_m=anatomy['face_height_m'],
        detail_boundary_controls=anchors[anatomy['contour']])
    protected_support=np.unique(faces[:face_envelope_receipt['retained_detail_triangles']])
    continuous,faces,surface_receipt=_refine_outer_surface(continuous,faces,protected_support,anatomy['face_height_m'],relax_surface=False)
    face_envelope_receipt['surface_refinement']=surface_receipt
    collisions=nonadjacent_intersections(continuous.astype(np.float32),faces)
    if len(collisions):raise ValueError('Portrait surface joining introduced nonadjacent intersections: '+str(len(collisions)))
    face_envelope_receipt['nonadjacent_intersections']=0
    parts=_semantic_hull_parts({'vertices':continuous,'faces':faces},views,categories,anatomy['face_height_m'],float(fitted[anchors[152],2]),locked_skin_vertices=anchors)
    parts['anatomy']=parts.pop('skin_envelope')
    for part in parts.values():part['method']='continuous observed bust envelope with a conforming fitted anatomical face graft'
    timing['semantic_hair_clothing_volume']=time.perf_counter()-stage;stage=time.perf_counter()
    parts={'anatomy':parts.pop('anatomy'),**parts}
    # Eyeballs are independent editable surfaces anchored to template eye joints.
    for eye_index,landmark_ids in enumerate(([33,133,159,145],[263,362,386,374])):
        rim=fitted[anchors[landmark_ids]];radius=float(np.linalg.norm(rim[0]-rim[1])*.53)
        centre=rim.mean(0);centre[1]+=radius*.78
        sphere=trimesh.creation.uv_sphere(radius=radius,count=[24,24]);ev=np.asarray(sphere.vertices)+centre
        parts['eye_'+str(eye_index)]={'vertices':ev,'faces':np.asarray(sphere.faces),'method':'anatomical spherical prior anchored to fitted eye joint','radius_m':radius}
    entity_id=args.get('entity_id','reconstructed_portrait');geometry_parts=[];materials={};artifacts=[];part_reports={};anatomy_vertex_map=None
    from .reconstruction_appearance import appearance_context,fused_projective_texture
    appearance=appearance_context(parts,views,images,categories)
    for name,part in parts.items():
        category=1 if name.startswith('hair') else 4 if name.startswith('clothing') else 5 if name=='accessories' else 3
        samples=[im[(labels==category)&view['mask']] for view,im,labels in zip(views,images,categories) if view['role']!='heldout']
        samples=[x for x in samples if len(x)];default_color=tuple(np.median(np.concatenate(samples),axis=0).astype(int)) if samples else (130,100,85)
        # Parts are editable semantic groups, but a triangle can straddle a true
        # skin/garment or hair/skin boundary. Rejecting the other foreground class
        # there replaces observed detail with a flat prior and makes triangular
        # seams. The continuous envelope shares all foreground evidence; only
        # independently overlapping eyeballs keep their surface-class constraint.
        allowed=(2,3) if name.startswith('eye') else (1,2,3,4,5)
        tex=fused_projective_texture(part['vertices'],part['faces'],views,images,root,entity_id+'-'+name,
                                    context=appearance,allowed_labels=allowed,default_color=default_color,normals_override=part.get('normals'))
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
        if name=='anatomy':anatomy_vertex_map={int(part['original_vertices'][k]):v for k,v in tex['original_first'].items()}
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
