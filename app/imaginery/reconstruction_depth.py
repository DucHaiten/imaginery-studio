"""Actual learned monocular and calibrated multi-view depth producers.

The shipped small ONNX model predicts relative inverse depth. Metric output is
only reported after explicit anchor calibration. Stereo derives scale from the
camera baseline. Model inference does not certify unseen geometry.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from .store import atomic_json, digest
from .reconstruction import camera_model, project_points, unproject_depth

_SESSIONS={}


def verified_model(package=None):
    path=Path(package) if package else Path(__file__).resolve().parents[2]/'runtime'/'models'/'depth-anything-v2-small'
    manifest=json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    hashes=[]
    for item in manifest['files']:
        file=path/item['path']
        sha=hashlib.sha256(file.read_bytes()).hexdigest()
        if sha!=item['sha256']:raise ValueError('Depth model package hash mismatch: '+str(file))
        hashes.append((item['path'],sha))
    return path,manifest,digest(hashes)


def monocular_inverse_depth(image, *, package=None, threads=2, input_size=None, provider='cpu'):
    from .runtime_paths import private_onnxruntime
    ort = private_onnxruntime()
    start=time.perf_counter();path,manifest,identity=verified_model(package)
    processor=json.loads((path/'preprocessor_config.json').read_text())
    providers=['CPUExecutionProvider']
    if provider!='cpu':
        mapping={'cuda':'CUDAExecutionProvider','directml':'DmlExecutionProvider','coreml':'CoreMLExecutionProvider'}
        chosen=mapping.get(provider)
        if chosen not in ort.get_available_providers():raise ValueError('Requested ONNX execution provider is unavailable: '+str(provider))
        providers=[chosen,'CPUExecutionProvider']
    cache_key=(str(path.resolve()),identity,tuple(providers),int(threads))
    if cache_key not in _SESSIONS:
        options=ort.SessionOptions();options.intra_op_num_threads=int(threads);options.inter_op_num_threads=1
        _SESSIONS[cache_key]=ort.InferenceSession(str(path/manifest['model_path']),sess_options=options,providers=providers)
    session=_SESSIONS[cache_key]
    if isinstance(image,(str,Path)):image=Image.open(image).convert('RGB')
    elif not isinstance(image,Image.Image):image=Image.fromarray(np.asarray(image,dtype=np.uint8)).convert('RGB')
    else:image=image.convert('RGB')
    width,height=image.size;size=int(input_size or processor['size']['height']);multiple=int(processor.get('ensure_multiple_of',14))
    scale_h=size/height;scale_w=size/width
    scale=scale_w if abs(1-scale_w)<abs(1-scale_h) else scale_h
    resized_w=max(multiple,round(width*scale/multiple)*multiple);resized_h=max(multiple,round(height*scale/multiple)*multiple)
    if resized_w*resized_h>4*1024*1024:raise ValueError('Depth network input exceeds the declared pixel budget')
    # PIL bicubic matches the selected DPT processor configuration (resample=3).
    rgb=np.asarray(image.resize((resized_w,resized_h),Image.Resampling.BICUBIC),dtype=np.float32)
    rgb*=float(processor.get('rescale_factor',1/255))
    rgb=(rgb-np.asarray(processor['image_mean'],np.float32))/np.asarray(processor['image_std'],np.float32)
    tensor=np.ascontiguousarray(rgb.transpose(2,0,1)[None]);raw=np.asarray(session.run(None,{session.get_inputs()[0].name:tensor})[0])[0]
    import cv2
    result=cv2.resize(raw,(width,height),interpolation=cv2.INTER_CUBIC).astype(np.float32)
    if not np.isfinite(result).all() or np.ptp(result)<=0:raise RuntimeError('Depth inference returned invalid or constant output')
    return {'inverse_depth':result,'model':manifest['model'],'model_revision':manifest['revision'],
            'model_identity':identity,'providers':session.get_providers(),'network_size':[resized_w,resized_h],
            'output_semantics':'relative_inverse_depth','scale_status':'unmeasured','elapsed_seconds':time.perf_counter()-start}


def calibrate_inverse_depth(relative, anchors):
    """Fit inverse-metre = a * relative + b from observed pixel/depth anchors."""
    relative=np.asarray(relative,float);samples=[];targets=[]
    for anchor in anchors:
        x,y=anchor['xy'];d=float(anchor['depth_m'])
        if not math.isfinite(d) or d<=0:raise ValueError('Metric depth anchors must be positive')
        if not (0<=x<=relative.shape[1]-1 and 0<=y<=relative.shape[0]-1):raise ValueError('Depth anchor outside image')
        samples.append(float(ndimage.map_coordinates(relative,[[y],[x]],order=1,mode='nearest')[0]));targets.append(1/d)
    if len(samples)<2 or np.ptp(samples)<1e-7:raise ValueError('Metric inverse-depth calibration needs two distinguishable depth anchors')
    a,b=np.linalg.lstsq(np.column_stack([samples,np.ones(len(samples))]),targets,rcond=None)[0]
    if a<=0:raise ValueError('Depth anchors conflict with predicted near/far order')
    inverse=a*relative+b;depth=np.full(relative.shape,np.nan);valid=inverse>0;depth[valid]=1/inverse[valid]
    predicted=1/(a*np.asarray(samples)+b);errors=predicted-1/np.asarray(targets)
    return depth,{'scale_status':'metric_from_depth_anchors','inverse_scale':float(a),'inverse_offset':float(b),
                  'anchors':anchors,'anchor_rmse_m':float(np.sqrt(np.mean(errors**2))),
                  'invalid_fraction':float((~valid).mean())}


def stereo_depth(left,right,left_camera,right_camera, *, near_m,far_m,planes=96,window=5,
                 uniqueness=.02,left_mask=None,cancel=None):
    """Plane-sweep photometric stereo for arbitrary calibrated perspective cameras.

    Depth planes are uniformly spaced in inverse depth. Matching is local ZNCC;
    confidence uses the best non-neighbour competitor. Occlusions and constant
    patches remain invalid instead of being painted with an arbitrary depth.
    """
    start=time.perf_counter();a=np.asarray(left,float);b=np.asarray(right,float)
    if a.ndim==3:a=a[...,:3]@np.array([.2126,.7152,.0722])
    if b.ndim==3:b=b[...,:3]@np.array([.2126,.7152,.0722])
    ca=camera_model(left_camera);cb=camera_model(right_camera)
    if a.shape!=(ca['height'],ca['width']) or b.shape!=(cb['height'],cb['width']):raise ValueError('Stereo images and calibration differ')
    near_m=float(near_m);far_m=float(far_m)
    if not 0<near_m<far_m or int(planes)<4 or int(planes)>512:raise ValueError('Invalid stereo depth search interval')
    h,w=a.shape;yy,xx=np.indices((h,w));pixels=np.column_stack([xx.ravel(),yy.ravel()])
    depths=1/np.linspace(1/near_m,1/far_m,int(planes));costs=[]
    ma=ndimage.uniform_filter(a,size=window);va=ndimage.uniform_filter(a*a,size=window)-ma*ma
    for depth in depths:
        if cancel and cancel():raise InterruptedError('Stereo reconstruction cancelled')
        xyz=unproject_depth(np.full(h*w,depth),ca,pixels);uv,z=project_points(xyz,cb)
        inside=(z>0)&(uv[:,0]>=0)&(uv[:,0]<=b.shape[1]-1)&(uv[:,1]>=0)&(uv[:,1]<=b.shape[0]-1)
        warped=ndimage.map_coordinates(b,[uv[:,1],uv[:,0]],order=1,mode='nearest').reshape(h,w)
        mb=ndimage.uniform_filter(warped,size=window);vb=ndimage.uniform_filter(warped*warped,size=window)-mb*mb
        cov=ndimage.uniform_filter(a*warped,size=window)-ma*mb
        corr=cov/np.sqrt(np.maximum(va*vb,1e-12));cost=1-np.clip(corr,-1,1)
        valid=ndimage.minimum_filter(inside.reshape(h,w),size=window)&(va>1e-6)&(vb>1e-6)
        costs.append(np.where(valid,cost,3).astype(np.float32))
    volume=np.stack(costs);best_index=np.argmin(volume,axis=0);best=np.take_along_axis(volume,best_index[None],axis=0)[0]
    competitor=volume.copy()
    for offset in (-1,0,1):
        index=np.clip(best_index+offset,0,len(depths)-1);np.put_along_axis(competitor,index[None],np.inf,axis=0)
    second=competitor.min(0);confidence=np.maximum(0,second-best)
    valid=(best<.6)&(confidence>=uniqueness)&(best_index>0)&(best_index<len(depths)-1)
    if left_mask is not None:valid&=np.asarray(left_mask,dtype=bool)
    # Parabolic sub-plane refinement stays within the two adjacent samples.
    lo=np.maximum(best_index-1,0);hi=np.minimum(best_index+1,len(depths)-1)
    cm=np.take_along_axis(volume,lo[None],axis=0)[0];cp=np.take_along_axis(volume,hi[None],axis=0)[0]
    denominator=cm-2*best+cp;offset=np.where(abs(denominator)>1e-8,.5*(cm-cp)/np.where(abs(denominator)>1e-8,denominator,1),0)
    index=best_index+np.clip(offset,-1,1);inverse=1/near_m+index/(len(depths)-1)*(1/far_m-1/near_m)
    result=np.full((h,w),np.nan);result[valid]=1/inverse[valid]
    return {'depth':result,'confidence':confidence,'valid_fraction':float(valid.mean()),
            'depth_range_m':[near_m,far_m],'planes':int(planes),'window':window,
            'scale_status':'metric_from_calibrated_baseline' if ca['scale_status'].startswith('metric') and cb['scale_status'].startswith('metric') else 'camera_gauge',
            'method':'calibrated inverse-depth plane sweep with local normalized correlation','elapsed_seconds':time.perf_counter()-start}


def estimate_depth(args,root):
    from .reference import _resolve,_array,_persist_array,_asset,_sha
    root=Path(root);method=args.get('method','monocular');start=time.perf_counter()
    inputs=[args['left'],args['right']] if method=='stereo' else [args['image']]
    identity={'arguments':args,'inputs':[_asset(_resolve(path,root),root) for path in inputs],
              'implementation':_sha(__file__),'model':verified_model(args.get('model_package'))[2] if method=='monocular' else None}
    cache=root/'history'/'depth'/(digest(identity)+'.json')
    if cache.is_file():
        previous=json.loads(cache.read_text());records=[v for v in previous.values() if isinstance(v,dict) and v.get('path') and v.get('sha256')]
        if previous.get('identity')==identity and all(_resolve(r['path'],root).is_file() and _sha(_resolve(r['path'],root))==r['sha256'] for r in records):
            previous['cache_hit']=True;previous['elapsed_seconds']=time.perf_counter()-start;return previous
    if method=='stereo':
        left=np.asarray(Image.open(_resolve(args['left'],root)).convert('RGB'));right=np.asarray(Image.open(_resolve(args['right'],root)).convert('RGB'))
        result=stereo_depth(left,right,args['left_camera'],args['right_camera'],
            **{k:args[k] for k in ('near_m','far_m','planes','window','uniqueness') if k in args})
        depth=result.pop('depth');confidence=result.pop('confidence');result['depth']=_persist_array(depth,root,'stereo-depth');result['confidence']=_persist_array(confidence,root,'stereo-confidence')
    elif method=='monocular':
        image_path=_resolve(args['image'],root);result=monocular_inverse_depth(image_path,package=args.get('model_package'),threads=args.get('threads',2),input_size=args.get('input_size'),provider=args.get('provider','cpu'))
        relative=result.pop('inverse_depth');result['relative_inverse_depth']=_persist_array(relative,root,'relative-inverse-depth')
        if args.get('anchors'):
            depth,calibration=calibrate_inverse_depth(relative,args['anchors']);result.update(calibration);result['depth']=_persist_array(depth,root,'metric-depth')
        elif args.get('assumed_depth_range_m'):
            near,far=map(float,args['assumed_depth_range_m'])
            if not 0<near<far:raise ValueError('Assumed depth range must be increasing and positive')
            low,high=np.percentile(relative,[1,99]);fraction=np.clip((relative-low)/max(high-low,1e-12),0,1)
            depth=1/(1/far+fraction*(1/near-1/far));result['depth']=_persist_array(depth,root,'assumed-depth');result['scale_status']='assumed';result['assumed_depth_range_m']=[near,far]
        result['input_image']=_asset(image_path,root)
        low,high=np.percentile(relative,[1,99]);visual=(np.clip((relative-low)/max(high-low,1e-12),0,1)*255).astype(np.uint8)
        preview=root/'references'/'derived'/('depth-preview-'+digest(result['relative_inverse_depth'])[:20]+'.png');Image.fromarray(visual).save(preview);result['preview']=_asset(preview,root)
    else:raise ValueError('Depth method must be monocular or stereo')
    result['elapsed_seconds']=time.perf_counter()-start;result['cache_hit']=False;result['identity']=identity
    atomic_json(cache,result)
    return result
