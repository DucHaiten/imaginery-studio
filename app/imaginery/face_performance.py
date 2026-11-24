"""Target-bound facial performance from real video observations or aligned speech.

Video expression deltas are inferred from detected landmarks after removing a
similarity head pose. Speech visemes are generated controls, explicitly distinct
from observed motion. Both author native morph clips and protect nonfacial parts.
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
from scipy.spatial import cKDTree

from .store import digest,atomic_json

FACE_PERFORMANCE_COMMANDS={
    'face.bind_ocular_region':'Bind source-owned eyelid sleeves, visible iris/pupil and native gaze joints while preserving retained oral source and material coordinates.',
    'face.animate_ocular':'Compose editable blink and look controls with an existing speech and body performance on the same clock.',
    'face.bind_oral_region':'Bind retained lip rims, source oral components and a native jaw joint while preserving the actor and its surface strokes.',
    'face.build_rig':'Bind target facial landmarks, active skin vertices and protected neck/clothing to a reusable facial deformation rig.',
    'face.from_video':'Infer facial expression from actual decoded video landmarks and author a target-preserving native morph clip.',
    'face.from_audio':'Generate target viseme deformations from sample-aligned speech phonemes and author a native morph clip.',
    'face.evaluate':'Re-evaluate the imported facial clip at independent times and measure protected-region and deformation round-trip errors.',
}


def target_entity_id(source,args):
    """Resolve the existing facial target without loading or writing assets."""
    config=source.get('reference_pipeline',{});target=args.get('entity_id')
    if target is None:
        targets=config.get('targets',[])
        if len(targets)==1:target=targets[0]
        else:
            matching=[record for record in source.get('face_performances',{}).values() if set(record['entity_ids'])==set(targets)]
            if matching:target=matching[-1]['entity_id']
            else:raise ValueError('Select a facial target entity')
    return target


def _target(source,args,root):
    from .reference import _target_mesh,_remap_landmarks,load_views
    config=source.get('reference_pipeline',{});target=target_entity_id(source,args)
    entity=next((e for e in source['entities'] if e['id']==target),None)
    if entity is None:raise ValueError('Facial target entity does not exist')
    previous=[record for record in source.get('face_performances',{}).values() if record['entity_id']==target]
    entity_ids=previous[-1]['entity_ids'] if previous else [target]
    vertices,faces,parts=_target_mesh(source,root,entity_ids);transform=np.asarray(parts[0]['world_transform']);inverse=np.linalg.inv(transform)
    local=vertices@inverse[:3,:3].T+inverse[:3,3]
    views=load_views(config,root) if config.get('views') else []
    for view in views:
        view['landmarks']=[point for point in view.get('landmarks',[]) if point.get('entity_id',target) in entity_ids]
    views=_remap_landmarks(views,parts)
    anchors={}
    semantic=entity.get('geometry',{}).get('authoring',{}).get('semantic_landmarks',{})
    for name,point in semantic.items():
        if not str(name).startswith('face_'):continue
        matching=[p for p in parts if point.get('part_id') in {None,p['part_id']}]
        if len(matching)==1:anchors[int(str(name)[5:])]=int(point['vertex'])+matching[0]['vertex_offset']
    for view in sorted(views,key=lambda v:len(v.get('landmarks',[])),reverse=True):
        for point in view.get('landmarks',[]):
            name=str(point.get('id',''))
            if not name.startswith('face_') or 'vertex' not in point:continue
            if point.get('entity_id',target) not in entity_ids:continue
            anchors.setdefault(int(name[5:]),int(point['vertex']))
    for key,value in args.get('landmark_vertices',{}).items():anchors[int(str(key).removeprefix('face_'))]=int(value)
    required={10,152,33,133,263,362,13,14,61,291}
    inferred=[]
    if not required<=set(anchors) and len(anchors)>=30:
        from scipy.interpolate import RBFInterpolator
        from .reconstruction_portrait import load_anatomy
        prior=load_anatomy();canonical=prior['vertices'][prior['landmark_vertices']];known=np.array(sorted(anchors))
        control,inverse=np.unique(canonical[known],axis=0,return_inverse=True);dest=np.zeros_like(control)
        np.add.at(dest,inverse,local[[anchors[int(i)] for i in known]]);dest/=np.bincount(inverse)[:,None]
        warp=RBFInterpolator(control,dest,kernel='thin_plate_spline',smoothing=.000001,neighbors=min(40,len(control)))
        candidates=np.concatenate([np.arange(p['vertex_offset'],p['vertex_offset']+p['vertices']) for p in parts if p['part_id']=='anatomy']) if any(p['part_id']=='anatomy' for p in parts) else np.arange(len(local))
        tree=cKDTree(local[candidates])
        for semantic_id in sorted(required-set(anchors)):
            position=warp(canonical[semantic_id:semantic_id+1])[0];distance,index=tree.query(position)
            if distance>np.linalg.norm(local[anchors[10]]-local[anchors[152]])*.08:continue
            anchors[semantic_id]=int(candidates[index]);inferred.append({'id':'face_'+str(semantic_id),'vertex':int(candidates[index]),
                'attachment_distance_m':float(distance),'method':'anatomical correspondence interpolation onto retained target surface; inferred anchor'})
    if not required<=set(anchors):raise ValueError('Target needs detected semantic facial anchors from reference reconstruction, or explicit landmark_vertices')
    if min(anchors.values())<0 or max(anchors.values())>=len(local):raise ValueError('Facial anchor outside target geometry')
    up=local[anchors[10]]-local[anchors[152]];height=float(np.linalg.norm(up));up/=height
    right=(local[anchors[263]]+local[anchors[362]]-local[anchors[33]]-local[anchors[133]])*.5
    right-=np.dot(right,up)*up;right/=np.linalg.norm(right);back=-np.cross(right,up)
    centre=np.mean(local[list(anchors.values())],axis=0);chin=local[anchors[152]]
    active=np.zeros(len(local),bool);allowed=args.get('part_ids',['anatomy','skin_envelope'])
    for part in parts:
        if part['part_id'] in allowed or len(parts)==1:
            active[part['vertex_offset']:part['vertex_offset']+part['vertices']]=True
    active&=((local-chin)@up>=-height*.04)
    active&=(np.linalg.norm((local-centre)/height,axis=1)<.95)
    active[np.asarray(args.get('protected_vertices',[]),int)]=False
    result = {'entity_id':target,'entity':entity,'entity_ids':entity_ids,'entities':[next(e for e in source['entities'] if e['id']==eid) for eid in entity_ids],
            'vertices':local,'faces':faces,'parts':parts,'anchors':anchors,'inferred_anchors':inferred,
            'height_m':height,'right':right,'up':up,'back':back,'active':active,'world_transform':transform}
    oral = [actor for actor in source.get('actors', {}).values() if actor['entity_id'] == target and actor.get('oral_region')]
    if oral:
        if len(oral) != 1:
            raise ValueError('Facial oral target needs one retained native owner')
        from .oral_region import validate_oral_binding
        result['oral_region'] = validate_oral_binding(oral[0], root)
    ocular = [actor for actor in source.get('actors', {}).values() if actor['entity_id'] == target and actor.get('ocular_region')]
    if ocular:
        if len(ocular) != 1: raise ValueError('Facial ocular target needs one retained native owner')
        from .ocular_region import validate_ocular_binding
        result['ocular_region'] = validate_ocular_binding(ocular[0], root)
    return result


def _field(rig,ids,deltas):
    ids=np.asarray(ids,int);controls=rig['vertices'][[rig['anchors'][int(i)] for i in ids]];deltas=np.asarray(deltas,float)
    # Correspondence maps may share anatomical vertices. Merge duplicates before
    # interpolation instead of introducing inconsistent duplicate constraints.
    unique,inverse=np.unique(controls,axis=0,return_inverse=True);combined=np.zeros_like(unique);count=np.bincount(inverse)
    np.add.at(combined,inverse,deltas);combined/=count[:,None]
    tree=cKDTree(unique);distance,nearest=tree.query(rig['vertices'],k=min(8,len(unique)))
    if distance.ndim==1:distance=distance[:,None];nearest=nearest[:,None]
    weights=1/np.maximum(distance,rig['height_m']*.012)**3;weights/=weights.sum(1)[:,None]
    displacement=np.sum(combined[nearest]*weights[:,:,None],axis=1)
    influence=np.exp(-(distance[:,0]/(rig['height_m']*.19))**2)
    displacement*=influence[:,None];displacement[~rig['active']]=0
    return displacement


def viseme_basis(rig):
    if rig.get('oral_region'):
        from .oral_region import viseme_basis as oral_viseme_basis
        return oral_viseme_basis(rig)
    anchors=rig['anchors'];mouth=[i for i in [0,13,14,17,37,39,40,61,84,91,146,181,267,269,270,291,314,321,375,405] if i in anchors]
    points=rig['vertices'][[anchors[i] for i in mouth]];centre=(rig['vertices'][anchors[13]]+rig['vertices'][anchors[14]])*.5
    horizontal=(points-centre)@rig['right'];vertical=(points-centre)@rig['up'];height=rig['height_m'];out={}
    lower=np.array([i in {14,17,84,91,146,181,314,321,375,405} for i in mouth]);upper=~lower
    delta=np.zeros_like(points);delta[lower]-=rig['up']*height*.065;delta[lower]+=rig['back']*height*.012;out['open']=_field(rig,mouth,delta)
    delta=-horizontal[:,None]*rig['right']*.22-rig['back']*height*.018
    delta[lower]-=rig['up']*height*.018;delta[upper]+=rig['up']*height*.006;out['round']=_field(rig,mouth,delta)
    delta=horizontal[:,None]*rig['right']*.16;delta[upper]+=rig['up']*height*.009;out['wide']=_field(rig,mouth,delta)
    delta=np.zeros_like(points);delta[upper]+=rig['up']*height*.014;delta[lower]-=rig['up']*height*.008;out['teeth']=_field(rig,mouth,delta)
    delta=-vertical[:,None]*rig['up']*.6;out['closed']=_field(rig,mouth,delta)
    return out


def _similarity_align(points,reference,stable):
    a=points[stable];b=reference[stable];ac=a-a.mean(0);bc=b-b.mean(0)
    u,s,vt=np.linalg.svd(ac.T@bc);rotation=u@vt
    if np.linalg.det(rotation)<0:u[:,-1]*=-1;rotation=u@vt
    scale=float(np.sum((ac@rotation)*bc)/max(np.sum(ac*ac),1e-20))
    return (points-a.mean(0))@rotation*scale+b.mean(0),{'scale':scale,'rotation':rotation.tolist(),'image_translation':(b.mean(0)-a.mean(0)@rotation*scale).tolist()}


def _compress(displacements,*,max_targets=32,max_error_m=.001):
    shape=displacements.shape;flat=np.asarray(displacements,float).reshape(shape[0],-1)
    gram=flat@flat.T;values,vectors=np.linalg.eigh(gram);order=np.argsort(values)[::-1];values=values[order];vectors=vectors[:,order]
    usable=int(np.count_nonzero(values>max(1e-18,values[0]*1e-12))) if len(values) else 0
    if not usable:return np.zeros((1,shape[1],3)),np.zeros((shape[0],1)),{'rank':1,'max_vertex_error_m':0.,'rms_vertex_error_m':0.}
    limit=min(int(max_targets),usable);basis=None;weights=None;error=None
    for rank in range(1,limit+1):
        coefficients=vectors[:,:rank];basis_flat=coefficients.T@flat;reconstructed=coefficients@basis_flat
        residual=(flat-reconstructed).reshape(shape);error=np.linalg.norm(residual,axis=2)
        if error.max()<=float(max_error_m) or rank==limit:
            norms=np.max(np.linalg.norm(basis_flat.reshape(rank,shape[1],3),axis=2),axis=1);norms=np.maximum(norms,.000001)/.01
            basis=(basis_flat/norms[:,None]).reshape(rank,shape[1],3);weights=coefficients*norms[None];break
    if error.max()>float(max_error_m):raise ValueError('Morph budget cannot preserve measured motion within max_vertex_error_m; increase max_targets')
    return basis,weights,{'rank':len(basis),'max_vertex_error_m':float(error.max()),'rms_vertex_error_m':float(np.sqrt(np.mean(error**2)))}


def _retain_other_face_channels(source,rig,times,basis,weights,names,root,receipt,args):
    """Replace only named oral controls on an existing native facial clock."""
    if not args.get('preserve_other_channels',True):
        return rig,times,basis,weights,names,receipt
    actors=[actor for key,actor in source.get('actors',{}).items()
            if actor['entity_id']==rig['entity_id'] and (not args.get('actor_id') or key==args['actor_id'])]
    if len(actors)!=1 or not actors[0].get('facial_composition'):
        return rig,times,basis,weights,names,receipt
    from .face_body_composition import _read
    from .ocular_region import _merge_clock
    actor=actors[0];binding,arrays=_read(actor,root)
    old=source['face_performances'][binding['performance_id']]
    retained=[(i,name) for i,name in enumerate(old['names']) if name not in names]
    if not retained:return rig,times,basis,weights,names,receipt
    if float(arrays['times'][0])!=float(times[0]) or float(arrays['times'][-1])!=float(times[-1]):
        raise ValueError('Retaining other facial controls requires the existing audio clock extent')
    clock=_merge_clock(arrays['times'],times,[])
    fresh=np.stack([np.interp(clock,times,weights[:,i]) for i in range(len(names))],axis=1)
    kept=np.stack([np.interp(clock,arrays['times'],arrays['weights'][:,i]) for i,_ in retained],axis=1)
    old_rows=np.searchsorted(clock,arrays['times'])
    if not np.array_equal(kept[old_rows],arrays['weights'][:,[i for i,_ in retained]]):
        raise ValueError('Speech edit failed to preserve retained facial control keys exactly')
    rig={**rig,'active':np.asarray(rig['active']) | arrays['active']}
    receipt={**receipt,'retained_other_channels':{
        'origin_performance_id':binding['performance_id'],'names':[name for _,name in retained],
        'original_key_values_exact':True,'interpolation':'Original piecewise linear channels on the union clock'}}
    return (rig,clock,np.concatenate([basis,arrays['basis'][[i for i,_ in retained]]]),
            np.concatenate([fresh,kept],axis=1),list(names)+[name for _,name in retained],receipt)


def _author_clip(source,rig,times,basis,weights,names,root,receipt,args):
    from .assets import export_glb,_read_gltf,_GLB,_accessor,_vertex_normals,Z_TO_Y,import_model,register_imported_clip_binding
    from .reference import _asset,_sha
    root=Path(root);times=np.asarray(times,float);weights=np.asarray(weights,float);basis=np.asarray(basis,float)
    if len(times)<2 or np.any(np.diff(times)<=0):raise ValueError('Facial clip needs two strictly increasing timestamps')
    if weights.shape!=(len(times),len(basis)) or basis.shape[1:]!=rig['vertices'].shape:raise ValueError('Facial morph dimensions disagree')
    if not np.isfinite(basis).all() or not np.isfinite(weights).all():raise ValueError('Facial morph controls must be finite')
    if np.any(basis[:,~rig['active']]!=0):raise ValueError('Facial morph changes protected neck or nonfacial geometry')
    if args.get('actor_id') or any(actor['entity_id']==rig['entity_id'] for actor in source.get('actors',{}).values()):
        from .face_body_composition import author_actor_face_clip
        matches=[(key,actor) for key,actor in source.get('actors',{}).items() if actor['entity_id']==rig['entity_id']]
        selected=args.get('actor_id') or (matches[0][0] if len(matches)==1 else None)
        actor=source.get('actors',{}).get(selected,{})
        prior=actor.get('facial_composition',{})
        args={**{key:prior[key] for key in ('body_motion_id','normal_policy','start_seconds','loop') if key in prior},**args}
        old_correction=actor.get('normal_correction')
        if old_correction:
            from .actor_normal_correction import read as read_correction
            read_correction(actor,root)
            source=copy.deepcopy(source)
            source['actors'][selected].pop('normal_correction')
        result=author_actor_face_clip(source,rig,times,basis,weights,names,root,receipt,args)
        if prior and args.get('preserve_other_channels',True) and 'evaluate' in source.get('timeline',{}):
            # Replacing controls on an existing clip does not change the
            # editor's current timeline evaluation state.
            result['source']['timeline']['evaluate']=source['timeline']['evaluate']
        if old_correction:
            from .actor_normal_correction import bake
            from .reference import _asset
            proposal=result['source'];updated=proposal['actors'][selected]
            binding,report=bake(updated,proposal,root,{'part_ids':old_correction['part_ids'],
                'max_angle_error_degrees':old_correction['max_angle_error_degrees'],
                'max_samples':args.get('normal_correction_max_samples',512)})
            updated['normal_correction']=binding
            report_path=Path(root)/binding['deformation']['path']
            report_path=report_path.parent/('face-rebind-'+old_correction['identity'][:24]+'.json')
            report={**report,'prior_binding_identity':old_correction['identity'],
                    'reason':'Facial controls changed; rebuild the same owned correction with its retained angular bound.'}
            if report_path.exists():
                if json.loads(report_path.read_text())!=report:
                    raise ValueError('Immutable facial normal-rebind receipt already has different contents')
            else:atomic_json(report_path,report)
            result['result']['normal_correction_rebuild']={
                'prior_identity':old_correction['identity'],'identity':binding['identity'],
                'part_ids':binding['part_ids'],'max_angle_error_degrees':binding['max_angle_error_degrees'],
                'sample_count':binding['sample_count'],'report':_asset(report_path,root)}
        return result
    identity=digest({'entity':rig['entity_id'],'rest':rig['vertices'].tolist(),'basis':hashlib.sha256(basis.tobytes()).hexdigest(),
                     'weights':weights.tolist(),'times':times.tolist(),'receipt':receipt,'implementation':_sha(__file__)})
    folder=root/'geometry'/'face_performance'/identity[:24];folder.mkdir(parents=True,exist_ok=True)
    isolated=copy.deepcopy(source);entity=copy.deepcopy(rig['entity']);entity.update(position=[0,0,0],rotation=[0,0,0],scale=[1,1,1],parent=None)
    isolated['entities']=[entity]+[copy.deepcopy(e) for e in rig['entities'] if e['id']!=rig['entity_id']]
    isolated['timeline']={'time':0,'duration':float(times[-1]),'fps':source.get('timeline',{}).get('fps',30),'tracks':[],'clips':[]};isolated.pop('actors',None)
    base_path=folder/'rest.glb';export_glb(isolated,root,base_path,export_mode='static_snapshot')
    document,buffers,images=_read_gltf(base_path);builder=_GLB();builder.doc=document;builder.binary=bytearray(buffers[0]);part_by_id={p['part_id']:p for p in rig['parts']}
    part_by_entity={p['entity_id']:p for p in rig['parts']}
    nodes=[]
    for node_index,node in enumerate(document['nodes']):
        if 'mesh' not in node:continue
        nodes.append(node_index);mesh=document['meshes'][node['mesh']];mesh['weights']=[0.]*len(basis);mesh.setdefault('extras',{})['targetNames']=list(names)
        for index,primitive in enumerate(mesh['primitives']):
            extra=primitive.get('extras',{});pid=extra.get('source_part_id');part=part_by_id.get(pid,part_by_entity.get(extra.get('source_entity_id'),rig['parts'][index]))
            offset=part['vertex_offset'];count=part['vertices'];base=_accessor(document,buffers,primitive['attributes']['POSITION']);faces=_accessor(document,buffers,primitive['indices']).reshape(-1,3).astype(int)
            if len(base)!=count:raise ValueError('Native GLB export changed facial vertex correspondence order')
            expected=rig['vertices'][offset:offset+count]@Z_TO_Y[:3,:3].T
            if not np.allclose(base,expected,atol=.000001):raise ValueError('Native GLB export changed facial rest coordinates')
            normals=_accessor(document,buffers,primitive['attributes']['NORMAL']);primitive['targets']=[]
            for delta in basis[:,offset:offset+count]:
                gltf_delta=delta@Z_TO_Y[:3,:3].T;normal_delta=_vertex_normals(base+gltf_delta,faces)-normals
                primitive['targets'].append({'POSITION':builder.accessor(gltf_delta,'VEC3',target=34962),
                                             'NORMAL':builder.accessor(normal_delta,'VEC3',target=34962)})
    sampler={'input':builder.accessor(times,'SCALAR',bounds=True),'output':builder.accessor(weights.reshape(-1),'SCALAR'),'interpolation':'LINEAR'}
    builder.doc['animations']=[{'name':args.get('clip_name','Facial performance'),'samplers':[sampler],
        'channels':[{'sampler':0,'target':{'node':node,'path':'weights'}} for node in nodes],
        'extras':{'imaginery_face_performance':receipt}}]
    path=folder/'performance.glb';builder.save(path)
    imported=import_model(path,root,asset_id='face-'+identity[:16]);proposal=copy.deepcopy(source);new_entities=[];ids=[]
    originals={e['id']:e for e in proposal['entities']};part_mapping={}
    for index,incoming in enumerate(imported['entities']):
        e=copy.deepcopy(incoming);part=rig['parts'][index];pid=part['part_id'] or str(index)
        e['id']=rig['entity_id'] if index==0 else rig['entity_id']+'/face/'+str(pid)
        e['name']=rig['entity']['name'] if index==0 else rig['entity']['name']+' / '+str(pid)
        e['geometry']['id']=pid
        if index==0:
            for field in ('position','rotation','scale','parent'):e[field]=copy.deepcopy(rig['entity'].get(field))
            e['geometry']['authoring']={'semantic_landmarks':{'face_'+str(i):{
                'part_id':next(p['part_id'] for p in rig['parts'] if p['vertex_offset']<=vertex<p['vertex_offset']+p['vertices']),
                'vertex':int(vertex-next(p['vertex_offset'] for p in rig['parts'] if p['vertex_offset']<=vertex<p['vertex_offset']+p['vertices'])),
                'evidence':'retained target anatomical correspondence'} for i,vertex in rig['anchors'].items()}}
        else:e['parent']=rig['entity_id']
        ids.append(e['id']);part_mapping[pid]=e['id'];new_entities.append(e)
    replacement=set(ids)|set(rig['entity_ids']);proposal['entities']=[e for e in proposal['entities'] if e['id'] not in replacement]+new_entities
    proposal['materials'].update(imported['materials']);assets={x['id']:x for x in proposal.get('assets',[])};assets.update({x['id']:x for x in imported['assets']});proposal['assets']=list(assets.values())
    for binding in proposal['timeline'].get('clips',[]):
        if set(binding.get('entity_ids',[]))&replacement:binding['enabled']=False
    binding=register_imported_clip_binding(proposal,imported['metadata'],ids);binding['loop']=bool(args.get('loop',False));binding['start']=float(args.get('start_seconds',0))
    proposal['timeline']['duration']=max(float(proposal['timeline'].get('duration',0)),float(times[-1]+binding['start']));proposal['timeline']['evaluate']=True
    config=proposal.get('reference_pipeline',{})
    if rig['entity_id'] in config.get('targets',[]):config['targets']=[x for x in config['targets'] if x!=rig['entity_id']]+ids
    for view in config.get('views',[]):
        for landmark in view.get('landmarks',[]):
            if landmark.get('entity_id')==rig['entity_id']:
                landmark['entity_id']=part_mapping.get(landmark.get('part_id'),rig['entity_id']);landmark.pop('part_id',None)
    arrays=folder/'deformation.npz';np.savez_compressed(arrays,rest=rig['vertices'],basis=basis,weights=weights,times=times,active=rig['active'],faces=rig['faces'])
    record={'id':identity[:24],'entity_id':rig['entity_id'],'entity_ids':ids,'clip_id':binding['id'],'parts':rig['parts'],
        'world_transform':rig['world_transform'].tolist(),'start_seconds':binding['start'],'loop':binding['loop'],
        'duration_seconds':float(times[-1]-times[0]),'morph_targets':len(basis),'keyframes':len(times),'names':list(names),
        'glb':_asset(path,root),'deformation':_asset(arrays,root),'producer':receipt,'protected_vertices':int((~rig['active']).sum()),
        'rest_identity_preserved':True,'inferred_anchors':rig['inferred_anchors'],'implementation_sha256':_sha(__file__)}
    proposal.setdefault('face_performances',{})[record['id']]=record
    evaluation=evaluate_face_performance(proposal,root,{'performance_id':record['id']});record['evaluation']=evaluation
    atomic_json(folder/'receipt.json',record)
    return {'source':proposal,'result':record}


def evaluate_face_performance(source,root,args=None):
    from .reference import _resolve,_sha,_target_mesh
    from .snapshot import prepare_snapshot
    args=args or {};records=source.get('face_performances',{});key=args.get('performance_id') or next(reversed(records),None)
    if key not in records:return {'status':'UNKNOWN','reason':'No facial performance is configured'}
    record=records[key]
    if record.get('owner')=='native_actor':
        from .face_body_composition import evaluate_composed_performance
        return evaluate_composed_performance(source,root,args)
    for name in ('glb','deformation'):
        if _sha(_resolve(record[name]['path'],root))!=record[name]['sha256']:return {'status':'FAIL','reason':'Facial performance dependency changed','dependency':name}
    with np.load(_resolve(record['deformation']['path'],root),allow_pickle=False) as data:
        rest=data['rest'];basis=data['basis'];weights=data['weights'];times=data['times'];active=data['active']
    checks=[];transform=np.asarray(record['world_transform']);max_error=0.;max_protected=0.;max_motion=0.
    fractions=args.get('sample_fractions',[.17,.43,.79]);sample_times=[float(times[0]+float(f)*(times[-1]-times[0])) for f in fractions]
    # Uniform fractions can all land in silence. Also inspect an interior time
    # of the strongest authored motion interval, never only exact control keys.
    strength=np.linalg.norm(weights[:-1]+weights[1:],axis=1)
    if len(strength) and strength.max()>0:
        index=int(np.argmax(strength));sample_times.append(float(times[index]*.63+times[index+1]*.37))
    for t in sorted(set(sample_times)):
        w=np.array([np.interp(t,times,weights[:,i]) for i in range(weights.shape[1])]);delta=np.einsum('k,knj->nj',w,basis)
        expected=(rest+delta)@transform[:3,:3].T+transform[:3,3]
        snapshot=prepare_snapshot(source,root,time=t+record['start_seconds']);actual,_,_=_target_mesh(snapshot,root,record['entity_ids'])
        if actual.shape!=expected.shape:return {'status':'FAIL','reason':'Evaluated facial geometry no longer matches retained target correspondence'}
        errors=np.linalg.norm(actual-expected,axis=1);max_error=max(max_error,float(errors.max()));max_motion=max(max_motion,float(np.linalg.norm(delta,axis=1).max()))
        protected_rest=rest@transform[:3,:3].T+transform[:3,3]
        protected=float(np.linalg.norm(actual[~active]-protected_rest[~active],axis=1).max()) if (~active).any() else 0.;max_protected=max(max_protected,protected)
        checks.append({'time_seconds':t+record['start_seconds'],'roundtrip_max_error_m':float(errors.max()),'protected_displacement_m':protected})
    tolerance=float(args.get('max_roundtrip_error_m',.00002))
    status='PASS' if max_error<=tolerance and max_protected<=tolerance else 'FAIL'
    return {'status':status,'sampled_times':checks,'max_roundtrip_error_m':max_error,'max_protected_displacement_m':max_protected,
            'max_expression_displacement_m':max_motion,'scope':'Actual native clip replay, target correspondence and protected geometry; not perceptual speech accuracy'}


def dispatch_face_performance(name,args,source,root):
    from .reference import _resolve,_asset,_persist_array
    args=copy.deepcopy(args or {});root=Path(root)
    if name=='face.evaluate':return {'result':evaluate_face_performance(source,root,args)}
    if name=='face.bind_oral_region':
        from .oral_region import bind_oral_region
        return bind_oral_region(source,root,args)
    if name=='face.bind_ocular_region':
        from .ocular_region import bind_ocular_region
        return bind_ocular_region(source,root,args)
    if name=='face.animate_ocular':
        from .ocular_region import animate_ocular
        return animate_ocular(source,root,args)
    rig=_target(source,args,root)
    if name=='face.build_rig':
        proposal=copy.deepcopy(source);record={'entity_id':rig['entity_id'],'landmark_vertices':{str(k):v for k,v in rig['anchors'].items()},
            'active_vertices':_persist_array(rig['active'],root,'face-active-vertices'),'protected_vertices':int((~rig['active']).sum()),
            'semantic_anchor_count':len(rig['anchors']),'height_m':rig['height_m'],'scale_status':'target_source_gauge',
            'inferred_anchors':rig['inferred_anchors']}
        proposal.setdefault('face_rigs',{})[rig['entity_id']]=record;return {'source':proposal,'result':record}
    if name=='face.from_video':
        from .video_observations import decode_video_frames
        from .reconstruction_portrait import detect_portrait
        decoded=decode_video_frames(_resolve(args['video'],root),frame_indices=args.get('frames'),
            frame_count=None if args.get('frames') is not None else int(args.get('frame_count',30)),max_frames=int(args.get('max_frames',120)))
        observations=[];valid=[];missing=[]
        for frame in decoded['frames']:
            detection=detect_portrait(frame['rgb'],args.get('portrait_package'),segment=False,face_index=args.get('face_index'))
            if detection['landmarks'] is None:missing.append(frame['index']);continue
            observations.append(detection['landmarks'][:468]);valid.append({k:v for k,v in frame.items() if k!='rgb'})
        if len(observations)<2:raise ValueError('Facial video needs two or more detected face observations')
        if missing and not args.get('allow_missing_observations',False):raise ValueError('Video contains undetected face frames; explicit allow_missing_observations is required to interpolate across them')
        reference=observations[0];stable=np.array([1,4,10,33,133,263,362,168,197,234,454]);ids=np.array(sorted(rig['anchors']));reference_height=np.linalg.norm(reference[10]-reference[152]);scale=rig['height_m']/max(reference_height,1e-6)
        deltas=[];poses=[]
        for points in observations:
            aligned,pose=_similarity_align(points,reference,stable);change=(aligned-reference)[ids]*scale
            vectors=change[:,0,None]*rig['right']-change[:,1,None]*rig['up']+change[:,2,None]*rig['back']
            displacement=_field(rig,ids,vectors);limit=float(args.get('max_expression_m',rig['height_m']*.18));length=np.linalg.norm(displacement,axis=1)
            displacement*=np.minimum(1,limit/np.maximum(length,1e-20))[:,None];deltas.append(displacement);poses.append(pose)
        deltas=np.asarray(deltas);times=np.array([f['time_seconds'] for f in valid]);source_origin=float(times[0]);times-=source_origin
        # Irregular PTS spacing determines the temporal smoother's actual interval.
        smoothing=float(args.get('temporal_smoothing_seconds',.035))
        for i in range(1,len(deltas)):
            blend=1-math.exp(-(times[i]-times[i-1])/max(smoothing,.000001));deltas[i]=deltas[i-1]*(1-blend)+deltas[i]*blend
        basis,weights,compression=_compress(deltas,max_targets=args.get('max_targets',32),max_error_m=args.get('max_vertex_error_m',.001))
        receipt={'method':'observed RGB facial landmarks; similarity pose removal; target-preserving spatial and temporal deformation',
            'motion_status':'inferred_from_observed_video','source':_asset(_resolve(args['video'],root),root),'frames':valid,'missing_frames':missing,
            'timestamp_basis':decoded['timestamp_basis'],'source_time_origin_seconds':source_origin,'compression':compression,
            'head_pose_candidates':poses,'head_pose_applied':False,'relative_depth':'learned landmark prior, not measured metric depth',
            'temporal_smoothing_seconds':smoothing}
        return _author_clip(source,rig,times,basis,weights,['observed_'+str(i) for i in range(len(basis))],root,receipt,args)
    if name=='face.from_audio':
        alignment=args.get('alignment')
        if isinstance(alignment,(str,Path)):alignment=json.loads(_resolve(alignment,root).read_text())
        if alignment is None:
            asset=source.get('media_assets',{}).get(args.get('audio_id'),{}) if isinstance(source.get('media_assets'),dict) else next((a for a in source.get('media_assets',[]) if a.get('id')==args.get('audio_id')),{})
            alignment=asset.get('alignment',asset)
        visemes=alignment.get('visemes',[]) if isinstance(alignment,dict) else []
        if not visemes:raise ValueError('Speech-driven face requires actual sample-aligned phoneme/viseme intervals')
        from .reference import _sha
        import soundfile as sf
        audio=args.get('audio',args.get('path'));media_assets=source.get('media_assets',{})
        if audio is None and args.get('audio_id') and isinstance(media_assets,dict):audio=media_assets.get(args['audio_id'],{}).get('path')
        if audio is None and isinstance(media_assets,dict):
            audio=next((item.get('path') for item in media_assets.values() if item.get('sha256')==alignment.get('audio_sha256') and item.get('path')),None)
        if not audio:raise ValueError('Speech-driven face needs the audio path or a registered matching audio_id')
        audio_path=_resolve(audio,root);info=sf.info(audio_path);audio_hash=_sha(audio_path)
        if alignment.get('audio_sha256',audio_hash)!=audio_hash:raise ValueError('Facial alignment is bound to different audio bytes')
        rate=alignment.get('sample_rate',args.get('sample_rate',0))
        if isinstance(rate,bool) or not isinstance(rate,(int,np.integer)) or rate<=0:
            raise ValueError('Speech alignment requires the actual integer audio sample_rate')
        basis_map=viseme_basis(rig);names=list(basis_map);sample_count=alignment.get('sample_count',max(v['end_sample'] for v in visemes))
        if rate!=info.samplerate or sample_count!=info.frames:raise ValueError('Facial alignment sample clock or extent differs from actual decoded audio')
        from .speech_articulation import articulate
        times,weights,articulation=articulate(visemes,rate,sample_count,names,
            mode=args.get('articulation_mode','continuous_v1'),transition_seconds=args.get('transition_seconds',.06))
        receipt={'method':'generated target visemes from sample-aligned speech intervals','motion_status':'generated_from_audio_alignment',
            'alignment_method':alignment.get('method'),'sample_rate':rate,'sample_count':sample_count,'visemes':copy.deepcopy(visemes),
            'audio':_asset(audio_path,root),'audio_sha256':audio_hash,
            'alignment_identity':digest(alignment),'articulation':articulation,
            'target_identity':'rest geometry retained; only semantic mouth controls deform active skin'}
        if rig.get('oral_region'):
            receipt.update(oral_binding_id=rig['oral_region'][0]['id'],
                target_identity='retained lip-rim soft fields and a native rigid jaw consume the stored oral binding')
        rig,times,basis,weights,names,receipt=_retain_other_face_channels(source,rig,times,
            np.stack(list(basis_map.values())),weights,names,root,receipt,args)
        return _author_clip(source,rig,times,basis,weights,names,root,receipt,args)
    raise KeyError('Unknown facial performance command: '+name)
