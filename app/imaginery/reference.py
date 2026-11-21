"""Project adapters for measured reference reconstruction and evaluation.

All mutating operations return a source proposal. StudioService commits that
proposal through ProjectStore once, preserving undo, repair scope and revision.
Derived arrays and images are immutable, content-addressed project dependencies.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .store import atomic_json, digest
from .file_io import relative_or_absolute_path
from .reconstruction import (camera_model, calibrate_camera, project_points,
    rasterize_mesh, silhouette_metrics, silhouette_boundary, depth_to_mesh,
    fit_mesh_multiview, triangulate_correspondences)


REFERENCE_COMMANDS = {
    'reference.configure': 'Bind calibrated images, masks, landmark/depth observations and held-out views to editable entities.',
    'reference.calibrate': 'Fit a camera from actual 3D-to-image correspondences and report pixel residuals.',
    'reference.fit': 'Jointly fit one editable mesh against all training views while preserving protected vertices.',
    'reference.evaluate': 'Measure current geometry against independent image, silhouette and depth observations.',
    'reference.segment': 'Detect portrait landmarks and semantic hair, skin, clothing masks from source pixels.',
    'reference.match': 'Match actual RGB features with ratio ambiguity and epipolar residuals.',
    'depth.import': 'Unproject calibrated optical-axis depth into a native editable mesh in metres/Z up.',
    'depth.estimate': 'Estimate image depth using a pinned local ONNX model or calibrated stereo; preserve its scale gauge.',
    'reconstruction.triangulate': 'Triangulate multi-camera tracks and reject degenerate parallax.',
    'reconstruction.visual_hull': 'Reconstruct a bounded three-dimensional occupancy from calibrated silhouettes.',
    'reconstruction.from_images': 'Produce masks, camera estimates and editable surface geometry from source images.',
    'reconstruction.from_video': 'Extract timestamped observations and reconstruct through the same image pipeline.',
    'reconstruction.portrait': 'Reconstruct editable head, neck, hair, eyes and clothing using automatic image observations and a generic anatomical prior.',
}


def _resolve(path, root):
    path=Path(path)
    return path if path.is_absolute() else Path(root)/path


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _array(value, root, *, image=False):
    if isinstance(value,dict):value=value['path']
    if isinstance(value,(str,Path)):
        path=_resolve(value,root)
        if path.suffix.lower()=='.npy':return np.load(path,allow_pickle=False)
        if path.suffix.lower()=='.npz':
            with np.load(path,allow_pickle=False) as z:return np.asarray(z['depth'] if 'depth' in z else z[z.files[0]])
        if path.suffix.lower()=='.json':return np.asarray(json.loads(path.read_text()))
        with Image.open(path) as im:return np.asarray(im.convert('L') if image else im)
    return np.asarray(value)


def _asset(path,root):
    path=Path(path).resolve();root=Path(root).resolve()
    return {'path':relative_or_absolute_path(path,root),'sha256':_sha(path)}


def _persist_array(array,root,label):
    array=np.asarray(array);identity=hashlib.sha256(array.dtype.str.encode()+str(array.shape).encode()+array.tobytes()).hexdigest()
    folder=Path(root)/'references'/'derived';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(label+'-'+identity[:24]+'.npy')
    if not path.exists():
        temporary=path.with_suffix('.tmp.npy');np.save(temporary,array,allow_pickle=False);os.replace(temporary,path)
    elif not np.array_equal(np.load(path,allow_pickle=False),array,equal_nan=True):
        raise ValueError('Content-addressed reference output was modified')
    return _asset(path,root)


def _normalize_view(view,root):
    result=copy.deepcopy(view)
    if not isinstance(result.get('id'),str) or not result['id']:raise ValueError('Reference view needs a stable ID')
    if result.get('role','fit') not in {'fit','heldout','observation'}:raise ValueError('Invalid reference view role')
    result.setdefault('role','fit');image=result.get('image')
    if image is not None:
        path=_resolve(image['path'] if isinstance(image,dict) else image,root)
        with Image.open(path) as im:width,height=im.size;im.verify()
        result['image']=_asset(path,root)
    else:
        width=result.get('camera',{}).get('width');height=result.get('camera',{}).get('height')
    result['camera']=camera_model(result['camera'],width,height)
    for field in ('mask','depth'):
        if result.get(field) is not None:
            array=_array(result[field],root,image=field=='mask')
            if array.ndim!=2 or array.shape!=(result['camera']['height'],result['camera']['width']):raise ValueError(f'{field} must match the source image dimensions')
            if field=='mask':array=array.astype(bool)
            else:array=array.astype(np.float64)
            result[field]=_persist_array(array,root,result['id']+'-'+field)
    landmarks=result.get('landmarks',[])
    for item in landmarks:
        if ('vertex' in item)==('face' in item):raise ValueError('Landmark needs exactly one vertex or face anchor')
        xy=np.asarray(item.get('xy'),dtype=float)
        if xy.shape!=(2,) or not np.isfinite(xy).all():raise ValueError('Landmark must contain finite source pixel coordinates')
        if 'face' in item and len(item.get('barycentric',[]))!=3:raise ValueError('Triangle landmark needs barycentric coordinates')
        if float(item.get('weight',1))<=0:raise ValueError('Landmark weight must be positive')
    return result


def configure_reference(source,args,project_dir):
    proposal=copy.deepcopy(source)
    views=[_normalize_view(v,project_dir) for v in args.get('views',[])]
    if not views or len({v['id'] for v in views})!=len(views):raise ValueError('Reference views must be nonempty with unique IDs')
    targets=args.get('targets',[args['entity_id']] if args.get('entity_id') else [])
    entity_ids={e['id'] for e in source['entities']}
    if not targets or not set(targets)<=entity_ids:raise ValueError('Reference targets must be existing entity IDs')
    config={'schema':'imaginery.reference.v1','targets':list(targets),'views':views,
            'criteria':copy.deepcopy(args.get('criteria',{})),
            'assumptions':copy.deepcopy(args.get('assumptions',[])),
            'fit_options':copy.deepcopy(args.get('fit_options',{}))}
    proposal['reference_pipeline']=config
    refs={r['id']:r for r in proposal.get('references',[]) if 'id' in r}
    for v in views:
        if v.get('image'):refs['reference-view-'+v['id']]={'id':'reference-view-'+v['id'],**v['image'],'role':v['role']}
    proposal['references']=list(refs.values())
    return {'source':proposal,'result':{'views':[v['id'] for v in views],'targets':targets,
                                      'criteria':config['criteria'],'schema':config['schema']}}


def load_views(config,root):
    result=[]
    for item in config['views']:
        view=copy.deepcopy(item)
        for key in ('image','mask','depth'):
            record=view.get(key)
            if isinstance(record,dict) and record.get('path'):
                path=_resolve(record['path'],root)
                if record.get('sha256') and _sha(path)!=record['sha256']:raise ValueError('Reference dependency changed: '+str(path))
        for key in ('mask','depth'):
            if view.get(key) is not None:view[key]=_array(view[key],root,image=key=='mask').astype(bool if key=='mask' else float)
        result.append(view)
    return result


def _target_mesh(source,root,targets):
    from .physics import scene_transforms,entity_meshes
    from .snapshot import prepare_snapshot
    transforms,visibility=scene_transforms(source);vertices=[];faces=[];parts=[];offset=0;face_offset=0
    entities={e['id']:e for e in source['entities']}
    compiled=None
    for target in targets:
        if target not in entities:raise ValueError('Reference target no longer exists: '+target)
        if not visibility[target]:continue
        entity=entities[target];meshes,problem=entity_meshes(entity,root)
        if problem:
            if compiled is None:compiled=prepare_snapshot(source,root)
            entity=next(e for e in compiled['entities'] if e['id']==target);meshes,problem=entity_meshes(entity,root)
        if problem:raise ValueError('Reference target geometry cannot be measured: '+target+':'+problem)
        for index,m in enumerate(meshes):
            transform=transforms[target];v=np.asarray(m['vertices'],float)@transform[:3,:3].T+transform[:3,3];f=np.asarray(m['faces'],int)
            vertices.append(v);faces.append(f+offset)
            parts.append({'entity_id':target,'part_index':index,'part_id':m.get('part_id'),
                          'vertex_offset':offset,'vertices':len(v),'face_offset':face_offset,'faces':len(f),
                          'world_transform':transform.tolist()})
            offset+=len(v);face_offset+=len(f)
    if not vertices:raise ValueError('No visible measured geometry in reference targets')
    return np.concatenate(vertices),np.concatenate(faces),parts


def _remap_landmarks(views,parts):
    output=copy.deepcopy(views)
    for view in output:
        for point in view.get('landmarks',[]):
            if point.get('entity_id'):
                matching=[p for p in parts if p['entity_id']==point['entity_id'] and (point.get('part_id') is None or p['part_id']==point['part_id'])]
                if len(matching)!=1:raise ValueError('Landmark entity/part anchor is ambiguous')
                part=matching[0]
                if 'vertex' in point:
                    if not 0<=point['vertex']<part['vertices']:raise ValueError('Local landmark vertex outside target part')
                    point['vertex']+=part['vertex_offset']
                if 'face' in point:
                    if not 0<=point['face']<part['faces']:raise ValueError('Local landmark face outside target part')
                    point['face']+=part['face_offset']
    return output


def _reference_identity(source,root,config):
    from .provenance import source_basis
    return {'source_basis':source_basis(source,root),'configuration':digest(config),
            'implementation':_sha(__file__),'numeric_implementation':_sha(Path(__file__).with_name('reconstruction.py'))}


def _overlay(view,rendered,vertices,faces,root,path):
    cam=view['camera']
    if view.get('image'):
        image=Image.open(_resolve(view['image']['path'],root)).convert('RGB')
    else:image=Image.new('RGB',(cam['width'],cam['height']),(28,30,36))
    pixels=np.asarray(image).copy();predicted=silhouette_boundary(rendered['mask']);pixels[predicted]=[20,240,150]
    if view.get('mask') is not None:pixels[silhouette_boundary(view['mask'])]=[255,90,40]
    image=Image.fromarray(pixels);draw=ImageDraw.Draw(image)
    for landmark in view.get('landmarks',[]):
        if 'vertex' in landmark:p=vertices[int(landmark['vertex'])]
        else:p=(vertices[faces[int(landmark['face'])]]*np.asarray(landmark['barycentric'])[:,None]).sum(0)
        xy,_=project_points(p[None],cam);x,y=xy[0];u,v=landmark['xy'];draw.line((float(x),float(y),float(u),float(v)),fill=(255,220,40),width=1)
        draw.ellipse((u-2,v-2,u+2,v+2),fill=(255,100,50));draw.ellipse((x-2,y-2,x+2,y+2),fill=(40,220,255))
    image.save(path)


def evaluate_reference(source,project_dir,criterion=None,*,write_evidence=True):
    start=time.perf_counter();config=source.get('reference_pipeline')
    if not config:return {'status':'UNKNOWN','reason':'Reference observations are not configured','scope':'reference geometry'}
    identity=_reference_identity(source,project_dir,config)
    identity['criterion_override']=copy.deepcopy(criterion or {})
    key=digest(identity)
    folder=Path(project_dir)/'history'/'reference'/key;path=folder/'evaluation.json'
    if path.is_file() and write_evidence:
        previous=json.loads(path.read_text())
        if previous.get('identity')==identity and all(_resolve(p['path'],project_dir).is_file() and _sha(_resolve(p['path'],project_dir))==p['sha256'] for p in previous.get('artifacts',[])):
            previous['cache_hit']=True;return previous
    vertices,faces,parts=_target_mesh(source,project_dir,config['targets']);views=_remap_landmarks(load_views(config,project_dir),parts)
    if write_evidence:folder.mkdir(parents=True,exist_ok=True)
    seen=np.zeros(len(faces),bool);reports=[];artifacts=[];all_landmark=[];all_depth=[];all_iou=[];all_boundary=[]
    sample_bary=np.array([[1/3,1/3,1/3],[.6,.2,.2],[.2,.6,.2],[.2,.2,.6],[.45,.45,.1],[.45,.1,.45],[.1,.45,.45]])
    surface_samples=np.einsum('sk,fkj->fsj',sample_bary,vertices[faces])
    sample_seen=np.zeros((len(faces),len(sample_bary)),bool)
    for view in views:
        cam=view['camera'];rendered=rasterize_mesh(vertices,faces,cam);visible=np.unique(rendered['face_ids'][rendered['mask']]);seen[visible]=True
        sample_xy,sample_z=project_points(surface_samples.reshape(-1,3),cam)
        sx,sy=np.rint(sample_xy).astype(int).T
        inside=(sx>=0)&(sx<cam['width'])&(sy>=0)&(sy<cam['height'])&(sample_z>cam['near_m'])
        observed=np.zeros(len(sx),bool);ids=np.repeat(np.arange(len(faces)),len(sample_bary))
        observed[inside]=rendered['face_ids'][sy[inside],sx[inside]]==ids[inside]
        sample_seen|=observed.reshape(sample_seen.shape)
        report={'id':view['id'],'role':view.get('role','fit'),'visible_triangles':int(len(visible)),
                'camera_calibration':cam['calibration'],'scale_status':cam['scale_status']}
        errors=[]
        for landmark in view.get('landmarks',[]):
            if landmark.get('visible',True) is False:continue
            if 'vertex' in landmark:
                if not 0<=int(landmark['vertex'])<len(vertices):raise ValueError('Landmark outside measured mesh')
                p=vertices[int(landmark['vertex'])]
            else:p=(vertices[faces[int(landmark['face'])]]*np.asarray(landmark['barycentric'])[:,None]).sum(0)
            xy,z=project_points(p[None],cam)
            error=float(np.linalg.norm(xy[0]-landmark['xy'])) if z[0]>cam['near_m'] else None
            errors.append({'id':landmark.get('id'),'error_px':error,'projected_xy':xy[0].tolist(),'depth_m':float(z[0])})
        if errors:
            valid=[x['error_px'] for x in errors if x['error_px'] is not None];report['landmarks']=errors
            report['landmark_rms_px']=float(np.sqrt(np.mean(np.square(valid)))) if len(valid)==len(errors) else None
            report['landmark_max_px']=max(valid) if len(valid)==len(errors) else None
            all_landmark.extend(valid)
            report['invalid_landmarks']=len(errors)-len(valid)
        if view.get('mask') is not None:
            report['silhouette']=silhouette_metrics(rendered['mask'],view['mask']);all_iou.append(report['silhouette']['iou'])
            if report['silhouette']['p95_boundary_px'] is not None:all_boundary.append(report['silhouette']['p95_boundary_px'])
        if view.get('depth') is not None:
            observed=np.asarray(view['depth']);valid=np.isfinite(observed)&(observed>cam['near_m'])&rendered['mask']
            if view.get('mask') is not None:valid&=view['mask']
            errors_depth=rendered['depth'][valid]-observed[valid]
            report['depth_samples']=int(valid.sum());report['depth_rmse_m']=float(np.sqrt(np.mean(errors_depth**2))) if valid.any() else None
            all_depth.extend(errors_depth.tolist())
        if write_evidence:
            overlay=folder/(view['id']+'-overlay.png');_overlay(view,rendered,vertices,faces,project_dir,overlay);artifacts.append(_asset(overlay,project_dir))
            report['overlay']=artifacts[-1]
        reports.append(report)
    triangle=vertices[faces];areas=np.linalg.norm(np.cross(triangle[:,1]-triangle[:,0],triangle[:,2]-triangle[:,0]),axis=1)/2
    coverage=float(np.dot(areas,sample_seen.mean(axis=1))/max(areas.sum(),1e-30));criteria=copy.deepcopy(config.get('criteria',{}))
    if criterion:criteria.update(criterion.get('thresholds',criterion.get('criteria',criterion)))
    supported={'max_landmark_rms_px','max_depth_rmse_m','min_silhouette_iou','max_boundary_p95_px','min_surface_coverage','require_heldout','require_metric_scale'}
    if set(criteria)-supported:raise ValueError('Unknown reference criteria: '+str(sorted(set(criteria)-supported)))
    metrics={'landmark_rms_px':float(np.sqrt(np.mean(np.square(all_landmark)))) if all_landmark else None,
             'depth_rmse_m':float(np.sqrt(np.mean(np.square(all_depth)))) if all_depth else None,
             'minimum_silhouette_iou':min(all_iou) if all_iou else None,
             'worst_boundary_p95_px':max(all_boundary) if all_boundary else None,'surface_coverage':coverage,
             'worst_view_landmark_rms_px':max((v['landmark_rms_px'] for v in reports if v.get('landmark_rms_px') is not None),default=None),
             'worst_view_depth_rmse_m':max((v['depth_rmse_m'] for v in reports if v.get('depth_rmse_m') is not None),default=None)}
    evaluations=[]
    key_map={'max_landmark_rms_px':('worst_view_landmark_rms_px','max'),'max_depth_rmse_m':('worst_view_depth_rmse_m','max'),
             'min_silhouette_iou':('minimum_silhouette_iou','min'),'max_boundary_p95_px':('worst_boundary_p95_px','max'),
             'min_surface_coverage':('surface_coverage','min')}
    for name,(metric,direction) in key_map.items():
        if name not in criteria:continue
        limit=float(criteria[name]);value=metrics[metric]
        if not math.isfinite(limit) or limit<0:raise ValueError('Reference criterion must be a nonnegative finite threshold')
        status='UNKNOWN' if value is None else ('PASS' if (value<=limit if direction=='max' else value>=limit) else 'FAIL')
        evaluations.append({'criterion':name,'threshold':limit,'measured':value,'status':status})
    if 'max_landmark_rms_px' in criteria and any(v.get('invalid_landmarks',0) for v in reports):
        evaluations.append({'criterion':'landmarks_in_front_of_camera','status':'FAIL','invalid':sum(v.get('invalid_landmarks',0) for v in reports)})
    if criteria.get('require_heldout'):
        heldout=[v for v in reports if v['role']=='heldout']
        measured=bool(heldout) and all(any(v.get(k) is not None for k in ('landmark_rms_px','silhouette','depth_rmse_m')) for v in heldout)
        evaluations.append({'criterion':'require_heldout','status':'PASS' if measured else 'FAIL','views':[v['id'] for v in heldout]})
    if criteria.get('require_metric_scale'):
        metric=all(v['camera']['scale_status'].startswith('metric') for v in views)
        evaluations.append({'criterion':'require_metric_scale','status':'PASS' if metric else 'UNKNOWN'})
    failed=any(x['status']=='FAIL' for x in evaluations);unknown=not evaluations or any(x['status']=='UNKNOWN' for x in evaluations)
    result={'schema':'imaginery.reference-evaluation.v1','status':'FAIL' if failed else 'UNKNOWN' if unknown else 'PASS',
            'identity':identity,'metrics':metrics,'criteria':evaluations,'views':reports,'parts':parts,
            'coverage':{'seen_triangles':int(seen.sum()),'total_triangles':len(faces),'area_fraction':coverage,
                        'unseen_triangle_indices':np.flatnonzero(~seen).tolist(),
                        'partially_sampled_triangle_indices':np.flatnonzero(sample_seen.any(axis=1)&~sample_seen.all(axis=1)).tolist(),
                        'samples_per_triangle':len(sample_bary),'method':'seven interior surface samples per triangle; exact z-buffer face visibility and area weighting; finite-resolution estimate'},
            'artifacts':artifacts,'cache_hit':False,'elapsed_seconds':time.perf_counter()-start,
            'scope':'Declared geometric fidelity metrics, not an identity classifier or proof of unseen shape',
            'assumptions':config.get('assumptions',[])}
    if write_evidence:atomic_json(path,result)
    return result


def _write_mesh_entity(vertices,faces,root,entity_id,*,uv=None,material='default',provenance=None):
    from .meshes import write_ply
    data={'vertices':np.asarray(vertices).tolist(),'faces':np.asarray(faces).tolist(),'uv':None if uv is None else np.asarray(uv).tolist()}
    key=digest(data);path=Path(root)/'geometry'/'reference'/('mesh-'+key[:24]+'.ply')
    if not path.exists():write_ply(path,vertices,faces,uv=uv)
    return {'id':entity_id,'name':entity_id.replace('_',' ').title(),'kind':'mesh','visible':True,
            'position':[0,0,0],'rotation':[0,0,0],'scale':[1,1,1],'parent':None,'material':material,'params':{},'tags':[],
            'geometry':{'path':os.path.relpath(path,root),'bounds':[np.min(vertices,axis=0).tolist(),np.max(vertices,axis=0).tolist()],
                        'authoring':{'type':'reference_reconstruction','schema':'imaginery.reference.v1','provenance':provenance or {}}}}


def _replace_or_add(source,entity,args):
    proposal=copy.deepcopy(source);existing=next((i for i,e in enumerate(proposal['entities']) if e['id']==entity['id']),None)
    if existing is None:proposal['entities'].append(entity)
    elif args.get('replace',False):proposal['entities'][existing]=entity
    else:raise ValueError('Reconstruction entity ID already exists; replace must be explicit')
    return proposal


def fit_reference(source,args,project_dir):
    config=source.get('reference_pipeline')
    if not config:raise ValueError('Configure reference observations before fitting')
    target=args.get('entity_id')
    if target is None:
        if len(config['targets'])!=1:raise ValueError('Select one entity to deform when multiple reference targets exist')
        target=config['targets'][0]
    vertices,faces,parts=_target_mesh(source,project_dir,[target])
    views=_remap_landmarks(load_views(config,project_dir),parts)
    options=copy.deepcopy(config.get('fit_options',{}));options.update(args.get('options',{}))
    allowed={'iterations','rigidity','prior_weight','max_step_m','protected_vertices','robust_px','silhouette_samples','depth_samples','min_improvement'}
    if set(options)-allowed:raise ValueError('Unknown reference fitting options: '+str(sorted(set(options)-allowed)))
    cancel_path=args.get('cancel_path');cancel=(lambda:Path(cancel_path).exists()) if cancel_path else None
    result=fit_mesh_multiview(vertices,faces,views,cancel=cancel,**options)
    proposal=copy.deepcopy(source);entity=next(e for e in proposal['entities'] if e['id']==target)
    original=copy.deepcopy(entity);new_parts=[]
    for part in parts:
        a,b=part['vertex_offset'],part['vertex_offset']+part['vertices'];fa,fb=part['face_offset'],part['face_offset']+part['faces']
        transform=np.asarray(part['world_transform']);inverse=np.linalg.inv(transform)
        local=result['vertices'][a:b]@inverse[:3,:3].T+inverse[:3,3];part_faces=faces[fa:fb]-a
        uv=None
        geometry=original.get('geometry',{});active=geometry.get('parts') if geometry.get('render_parts') is not False and geometry.get('parts') else [geometry]
        old_part=active[part['part_index']]
        if old_part.get('path'):
            import trimesh
            old_mesh=trimesh.load(_resolve(old_part['path'],project_dir),force='mesh',process=False);uv=getattr(old_mesh.visual,'uv',None)
        built=_write_mesh_entity(local,part_faces,project_dir,target,uv=uv,material=entity.get('material','default'),
            provenance={'method':result['method'],'input_geometry_sha256':_sha(_resolve(old_part['path'],project_dir)) if old_part.get('path') else digest(old_part),
                        'training_views':result['training_views'],'heldout_views':result['heldout_views']})
        new_parts.append({**copy.deepcopy(old_part),**built['geometry']})
    entity['kind']='mesh';entity['geometry']=new_parts[0] if len(new_parts)==1 else {'parts':new_parts,'render_parts':True}
    serial={k:v for k,v in result.items() if k not in {'vertices','faces'}}
    serial['entity_id']=target;serial['vertex_count']=len(vertices);serial['triangle_count']=len(faces)
    serial['before']=evaluate_reference(source,project_dir,write_evidence=False)['metrics']
    serial['after']=evaluate_reference(proposal,project_dir,write_evidence=True)
    return {'source':proposal,'result':serial}


def dispatch_reference(name,args,source,project_dir):
    args=copy.deepcopy(args or {});root=Path(project_dir)
    if name=='reference.configure':return configure_reference(source,args,root)
    if name=='reference.evaluate':return {'result':evaluate_reference(source,root,args.get('criterion'))}
    if name=='reference.fit':return fit_reference(source,args,root)
    if name=='reference.calibrate':
        result=calibrate_camera(args['world_points'],args['image_points'],args['camera'])
        if args.get('view_id'):
            proposal=copy.deepcopy(source);view=next(v for v in proposal['reference_pipeline']['views'] if v['id']==args['view_id']);view['camera']=result['camera']
            return {'source':proposal,'result':result}
        return {'result':result}
    if name=='reconstruction.triangulate':return {'result':triangulate_correspondences(args['cameras'],args['tracks'],args.get('minimum_parallax_degrees',.5),args.get('max_error_px',3))}
    if name=='depth.import':
        depth=_array(args['depth'],root);camera=camera_model(args['camera']);mask=_array(args['mask'],root,image=True).astype(bool) if args.get('mask') is not None else None
        mesh=depth_to_mesh(depth,camera,mask=mask,**{k:args[k] for k in ('depth_scale','depth_offset','stride','max_depth_jump_m','backing_thickness_m') if k in args})
        entity=_write_mesh_entity(mesh['vertices'],mesh['faces'],root,args.get('entity_id','depth_surface'),uv=mesh['uv'],material=args.get('material','default'),provenance=mesh['provenance'])
        return {'source':_replace_or_add(source,entity,args),'result':{'entity_id':entity['id'],'vertices':len(mesh['vertices']),'triangles':len(mesh['faces']),'provenance':mesh['provenance']}}
    if name=='depth.estimate':
        from .reconstruction_depth import estimate_depth
        return {'result':estimate_depth(args,root)}
    if name=='reference.segment':
        from .reconstruction_portrait import detect_portrait
        result=detect_portrait(_array(args['image'],root),args.get('portrait_package'),face_index=args.get('face_index'))
        for field in ('landmarks','categories'):
            if result[field] is not None:result[field]=_persist_array(result[field],root,'portrait-'+field)
        return {'result':result}
    if name=='reference.match':
        from .reconstruction_images import match_images
        pair=args.get('images',[])
        if not isinstance(pair,(list,tuple)):raise ValueError('reference.match images must contain two image inputs')
        left=args.get('left',pair[0] if len(pair)>0 else None);right=args.get('right',pair[1] if len(pair)>1 else None)
        if left is None or right is None:raise ValueError('reference.match requires left and right image inputs')
        result=match_images(_array(left,root),_array(right,root),**{k:args[k] for k in ('ratio','max_features','epipolar_threshold_px') if k in args})
        result['inputs']=[_asset(_resolve(p['path'] if isinstance(p,dict) else p,root),root) for p in (left,right) if isinstance(p,(str,dict))]
        return {'result':result}
    if name=='reconstruction.portrait':
        from .reconstruction_portrait import reconstruct_portrait
        return reconstruct_portrait(args,source,root)
    if name in {'reconstruction.visual_hull','reconstruction.from_images','reconstruction.from_video'}:
        from .reconstruction_images import dispatch_images
        return dispatch_images(name,args,source,root)
    raise KeyError('Unknown reference command: '+name)
