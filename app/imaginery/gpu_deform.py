"""Checked all-influence deformation through an owned Direct3D 12 worker.

The software WARP adapter is an explicit native test substrate. It never
establishes a physical GPU claim. Every result names its actual adapter and
contains only data read after the native fence completed.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import struct
import subprocess
import tempfile
import time

import numpy as np

from .store import atomic_json, digest
from .provenance import file_sha256

SCHEMA='imaginery.gpu-deformation.v1'
INPUT_MAGIC=b'IMDGPU01'
OUTPUT_MAGIC=b'IMDOUT01'
MAX_ELEMENTS=4000000


def _array(value, shape, name, dtype=np.float64):
    result=np.asarray(value,dtype=dtype)
    if result.shape!=shape or not np.isfinite(result).all():
        raise ValueError(name+' has invalid shape or nonfinite values')
    return result


def _indices(value, length, name):
    raw=np.asarray(value)
    if raw.shape!=(length,) or raw.dtype.kind not in 'iu' or np.any(raw<0) or np.any(raw>MAX_ELEMENTS):
        raise ValueError(name+' requires bounded integer indices')
    return raw.astype('<u4')


def _affine(value, name):
    result=_array(value,(4,4),name)
    if not np.array_equal(result[3],[0,0,0,1]):
        raise ValueError(name+' must be an affine matrix with column-vector convention')
    singular=np.linalg.svd(result[:3,:3],compute_uv=False)
    if singular[-1]<=1e-12*max(1.,singular[0]):
        raise ValueError(name+' is singular or outside the supported conditioning domain')
    return result


def _csr(value, count, entries, name):
    offsets=_indices(value,count+1,name)
    if offsets[0]!=0 or offsets[-1]!=entries or np.any(offsets[1:]<offsets[:-1]):
        raise ValueError(name+' does not cover its complete input table')
    return offsets


def _float32(value,name):
    with np.errstate(over='ignore',invalid='ignore'):
        result=np.asarray(value,dtype='<f4')
    if not np.isfinite(result).all():raise ValueError(name+' cannot be represented by the admitted float32 profile')
    return result


def _preflight_tables(request):
    """Reject oversized logical tables before materializing their array copies."""
    n=len(request['rest_positions']);t=len(request['faces']);b=len(request['bone_rest_world'])
    if not 1<=n<=MAX_ELEMENTS or not 1<=t<=MAX_ELEMENTS or not 1<=b<=65536:
        raise ValueError('Deformation counts are outside the finite allocation domain')
    if len(request['bone_pose_world'])!=b:raise ValueError('Rest and pose palette counts differ')
    influences=request['influences'];count=len(influences['joints'])
    if not 1<=count<=MAX_ELEMENTS or len(influences['weights'])!=count or len(influences['offsets'])!=n+1:
        raise ValueError('Complete influence tables have inconsistent or oversized counts')
    morph_count=0
    for target in request.get('morphs',[]):
        length=len(target['indices']) if 'indices' in target else n
        if length>MAX_ELEMENTS or len(target['positions'])!=length:
            raise ValueError('Morph input has inconsistent or oversized counts')
        morph_count+=length
        if morph_count>MAX_ELEMENTS:raise ValueError('Morph input exceeds the finite allocation budget')
    if 3*t>MAX_ELEMENTS:raise ValueError('Complete adjacency exceeds the finite allocation budget')
    sizes=[16*n,4*(n+1),8*count,64*b,4*(n+1),32*morph_count,16*t,8*n,4*(n+1),12*t]
    minima=[4,4,8,4,4,32,4,4,4,4];groups=(n+255)//256
    native_bytes=48+sum(sizes)+2*sum(max(size,minimum) for size,minimum in zip(sizes,minima))+16*(6*n+3*t+4*groups)+64
    if native_bytes+128000000>512000000:
        raise ValueError('Deformation tables and native copies exceed the admitted worker memory budget')
    return native_bytes


def prepare(request):
    """Validate every input before an executable or device is contacted."""
    preflight_bytes=_preflight_tables(request)
    rest=np.asarray(request['rest_positions'],dtype=float)
    if rest.ndim!=2 or rest.shape[1]!=3 or not 1<=len(rest)<=MAX_ELEMENTS or not np.isfinite(rest).all():
        raise ValueError('Rest positions require a finite nonempty Nx3 array')
    n=len(rest);faces=np.asarray(request['faces'])
    if (faces.ndim!=2 or faces.shape[1]!=3 or not 1<=len(faces)<=MAX_ELEMENTS
            or faces.dtype.kind not in 'iu' or np.any(faces<0) or np.any(faces>=n)):
        raise ValueError('Faces contain an invalid or late vertex index')
    faces=faces.astype('<u4');t=len(faces)
    if any(len(set(map(int,face)))!=3 for face in faces):raise ValueError('A triangle repeats a vertex')
    bind=request['bone_rest_world'];pose=request['bone_pose_world'];b=len(bind)
    if not 1<=b<=65536 or len(pose)!=b:raise ValueError('The rest and pose palettes must have the same bounded bone count')
    for name in ('palette','mesh'):
        actual=request.get(name+'_generation');expected=request.get('expected_'+name+'_generation')
        if type(actual) is not int or actual<0 or type(expected) is not int or actual!=expected:
            raise ValueError(name+' generation is missing or stale')
    mr=_affine(request.get('mesh_rest_world',np.eye(4)),'mesh_rest_world')
    mp=_affine(request.get('mesh_pose_world',np.eye(4)),'mesh_pose_world')
    bind=np.array([_affine(x,'bone_rest_world') for x in bind]);pose=np.array([_affine(x,'bone_pose_world') for x in pose])
    palettes=np.array([np.linalg.inv(mp)@p@np.linalg.inv(r)@mr for r,p in zip(bind,pose)])
    packed_palette=_float32(palettes,'palette')
    for matrix in packed_palette:_affine(matrix.astype(float),'actual float32 palette')
    influence=request['influences'];joints=_indices(influence['joints'],len(influence['joints']),'joint indices')
    if not len(joints) or len(joints)>MAX_ELEMENTS or np.any(joints>=b):raise ValueError('Influence joint index is outside the complete palette')
    weights=_array(influence['weights'],(len(joints),),'weights')
    if np.any(weights<0):raise ValueError('Skin weights cannot be negative')
    offsets=_csr(influence['offsets'],n,len(joints),'influence offsets')
    if np.any(offsets[1:]==offsets[:-1]):raise ValueError('Every vertex needs its actual influence set')
    for start,end in zip(offsets[:-1],offsets[1:]):
        if not math.isclose(math.fsum(weights[start:end]),1.,rel_tol=0,abs_tol=1e-6):
            raise ValueError('Complete influence weights must sum to one without truncation')
    morph_rows=[[] for _ in range(n)]
    for target in request.get('morphs',[]):
        mode=target.get('mode','delta')
        if mode not in {'delta','absolute'}:raise ValueError('Unknown morph convention')
        indices=_indices(target.get('indices',list(range(n))),len(target.get('indices',rest)),'morph indices')
        if np.any(indices>=n) or len(set(map(int,indices)))!=len(indices):raise ValueError('Sparse morph indices must be unique and in range')
        values=_array(target['positions'],(len(indices),3),'morph positions');weight=float(target['weight'])
        if not math.isfinite(weight):raise ValueError('Morph weights must be finite')
        for index,value in zip(indices,values):morph_rows[int(index)].append((*value,weight,int(mode=='absolute'),0,0,0))
    morph_offsets=np.cumsum([0]+[len(x) for x in morph_rows],dtype=np.uint64)
    if morph_offsets[-1]>MAX_ELEMENTS:raise ValueError('Morph input exceeds the finite allocation budget')
    morph_type=np.dtype([('value','<f4',(3,)),('weight','<f4'),('absolute','<u4'),('padding','<u4',(3,))])
    morph=np.zeros(int(morph_offsets[-1]),dtype=morph_type);row=0
    for entries in morph_rows:
        for value in entries:
            morph[row]['value']=_float32(value[:3],'morph');morph[row]['weight']=_float32(value[3],'morph weight');morph[row]['absolute']=value[4];row+=1
    uv=_float32(_array(request.get('uv',np.zeros((n,2))),(n,2),'uv'),'uv')
    tangent=bool(request.get('require_tangents',False))
    if tangent:
        if 'uv' not in request:raise ValueError('Required tangent map has no UV coordinates')
        du=uv[faces[:,1]]-uv[faces[:,0]];dv=uv[faces[:,2]]-uv[faces[:,0]]
        with np.errstate(over='ignore',invalid='ignore'):
            determinant=du[:,0]*dv[:,1]-du[:,1]*dv[:,0]
        if not np.isfinite(determinant).all() or np.any(np.abs(determinant)<=1e-12):
            raise ValueError('Required tangent map is degenerate')
    # Separate seam vertices retain separate adjacency, even at the same point.
    rows=[[] for _ in range(n)]
    for face_id,face in enumerate(faces):
        for vertex in face:rows[int(vertex)].append(face_id)
    if any(not x for x in rows):raise ValueError('Isolated vertices have no defined surface normal')
    adjacency_offsets=np.cumsum([0]+[len(x) for x in rows],dtype=np.uint64)
    adjacency=np.asarray([f for row in rows for f in row],dtype='<u4')
    influences=np.zeros(len(joints),dtype=[('joint','<u4'),('weight','<f4')]);influences['joint']=joints;influences['weight']=_float32(weights,'weights')
    packed_rest=np.ones((n,4),dtype='<f4');packed_rest[:,:3]=_float32(rest,'positions')
    packed_faces=np.zeros((t,4),dtype='<u4');packed_faces[:,:3]=faces
    arrays=[packed_rest,offsets,influences,packed_palette,morph_offsets.astype('<u4'),morph,
            packed_faces,uv,adjacency_offsets.astype('<u4'),adjacency]
    header=INPUT_MAGIC+struct.pack('<10I',1,n,t,b,len(joints),len(morph),len(adjacency),int(tangent),0,0)
    payload=header+b''.join(x.tobytes() for x in arrays)
    groups=(n+255)//256
    native_bytes=len(payload)+2*sum(max(array.nbytes,array.dtype.itemsize) for array in arrays)+16*(6*n+3*t+4*groups)+64
    if native_bytes!=preflight_bytes:raise ValueError('Prepared native allocations differ from the admitted table counts')
    resource_contract={'worker_reserved_ram_bytes':512000000,'known_native_allocation_bytes':native_bytes,
                       'allocation_preflight':'logical counts checked before NumPy copies, morph bucketing and triangle adjacency',
                       'driver_and_compiler_allowance_bytes':128000000,'resident_monitor':'sampled, not an OS allocation guarantee'}
    if native_bytes+resource_contract['driver_and_compiler_allowance_bytes']>resource_contract['worker_reserved_ram_bytes']:
        raise ValueError('Deformation tables and native copies exceed the admitted worker memory budget')
    return {'payload':payload,'arrays':arrays,'vertex_count':n,'triangle_count':t,'bone_count':b,
            'bounds_groups':(n+255)//256,'input_sha256':hashlib.sha256(payload).hexdigest(),
            'quantization':'IEEE754 float32 input; row-major affine matrices acting on column vectors',
            'resource_contract':resource_contract,
            'generation':{'mesh':request['mesh_generation'],'palette':request['palette_generation']},
            'require_tangents':tangent}


def cpu_oracle(prepared):
    """Independent double-precision evaluation of the exact packed input."""
    rest,offsets,influences,palette,morph_offsets,morph,faces,uv,adj_offsets,adj=prepared['arrays']
    positions=[]
    for vertex,p in enumerate(rest.astype(float)):
        base=p[:3].copy();adjusted=base.copy()
        for entry in morph[int(morph_offsets[vertex]):int(morph_offsets[vertex+1])]:
            delta=entry['value'].astype(float)-(base if entry['absolute'] else 0)
            adjusted+=delta*float(entry['weight'])
        vector=np.r_[adjusted,1.];output=np.zeros(3)
        for influence in influences[int(offsets[vertex]):int(offsets[vertex+1])]:
            output+=(palette[int(influence['joint'])].astype(float)@vector)[:3]*float(influence['weight'])
        positions.append(output)
    return np.asarray(positions)


def _worker(root):
    path=Path(root)/'runtime/bin/imaginery-gpu-deform.exe'
    if platform.system()!='Windows' or not path.is_file():
        raise RuntimeError('The owned Windows Direct3D 12 deformation worker is unavailable')
    manifest=path.with_suffix('.json')
    if not manifest.is_file():raise RuntimeError('The native deformation worker has no build identity')
    identity=json.loads(manifest.read_text())
    if identity.get('executable_sha256')!=file_sha256(path):raise ValueError('The native deformation worker changed after its build')
    for relative,sha in identity['source_files'].items():
        if file_sha256(Path(root)/relative)!=sha:raise ValueError('The native deformation worker no longer matches its source')
    return path,identity


def probe(root):
    path,identity=_worker(root)
    result=subprocess.run([str(path),'--probe'],capture_output=True,text=True,timeout=30,check=True)
    return {**json.loads(result.stdout),'build_identity':identity}


def execute(request,root,*,output_dir=None):
    checked=prepare(request)
    backend=request.get('backend','d3d12')
    if backend not in {'d3d12','d3d12_warp'}:raise ValueError('Choose the physical D3D12 or explicit software WARP substrate')
    timeout=float(request.get('timeout_seconds',120))
    if not math.isfinite(timeout) or not 0<timeout<=300:
        raise ValueError('Native deformation timeout must be positive, finite and at most 300 seconds')
    path,build=_worker(root)
    shader=Path(root)/'app/imaginery/shaders/deform.hlsl';started=time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='imaginery-deform-') as folder:
        folder=Path(folder);input_path=folder/'input.bin';output_path=folder/'output.bin';input_path.write_bytes(checked['payload'])
        from .process_utils import process_group_options,terminate_process_tree
        from .resource_pool import admitted,resident_bytes
        budget=checked['resource_contract']['worker_reserved_ram_bytes'];peak=0
        with admitted({'cpu':1,'ram_bytes':budget},label='native:gpu.deform') as lease:
            worker=subprocess.Popen([str(path),str(input_path),str(output_path),str(shader),backend],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,**process_group_options())
            deadline=time.monotonic()+timeout
            try:
                lease.bind_process(worker.pid,owns_process_group=True)
                admission=lease.record()
                while True:
                    resident=resident_bytes(worker.pid);peak=max(peak,resident or 0)
                    if resident is not None and resident>budget:raise MemoryError('Native deformation exceeded its admitted resident RAM')
                    if time.monotonic()>deadline:raise TimeoutError('Native deformation exceeded its execution deadline')
                    try:stdout,stderr=worker.communicate(timeout=.025);break
                    except subprocess.TimeoutExpired:continue
            except BaseException:
                terminate_process_tree(worker);worker.communicate();raise
            finally:lease.measured(pid=worker.pid,peak_rss_bytes=peak)
        if worker.returncode or not output_path.is_file():raise RuntimeError('Native deformation failed: '+stderr[-2000:])
        native=json.loads(stdout);raw=output_path.read_bytes()
    n=checked['vertex_count'];t=checked['triangle_count'];groups=checked['bounds_groups']
    if raw[:8]!=OUTPUT_MAGIC or struct.unpack_from('<4I',raw,8)!=(1,n,t,groups):raise ValueError('Native output ABI or counts differ from the owned request')
    expected=24+(3*n+2*groups)*16+64
    if len(raw)!=expected:raise ValueError('Native readback has a truncated or oversized output')
    values=np.frombuffer(raw,dtype='<f4',count=(3*n+2*groups)*4,offset=24).reshape(-1,4)
    if not np.isfinite(values).all():raise ValueError('The native output is outside the finite profile')
    positions=values[:n,:3];normals=values[n:2*n,:3];tangents=values[2*n:3*n];bounds=values[3*n:].reshape(groups,2,4)[:,:,:3]
    if np.any(np.linalg.norm(normals,axis=1)<.99):raise ValueError('The deformed surface has an unresolved normal')
    if checked['require_tangents'] and np.any(np.linalg.norm(tangents[:,:3],axis=1)<.99):raise ValueError('The deformed surface has an unresolved tangent')
    lower=bounds[:,0].min(axis=0);upper=bounds[:,1].max(axis=0)
    if np.any(positions<lower) or np.any(positions>upper):raise ValueError('Readback bounds do not enclose every actual vertex')
    hardware=native.get('hardware_gpu') is True
    adapter=native.get('adapter',{})
    if hardware and (adapter.get('software_flag') or (adapter.get('vendor_id')==0x1414 and adapter.get('device_id')==0x8c)):
        raise ValueError('Native adapter identity contradicts a physical GPU claim')
    if backend=='d3d12' and not hardware:raise ValueError('Physical GPU request was replaced by a software adapter')
    if native.get('fence_completed',0)<native.get('fence_submitted',1):raise ValueError('Output became visible before its native fence')
    timestamps=struct.unpack_from('<8Q',raw,len(raw)-64);frequency=native['timestamp_frequency']
    durations=[(timestamps[i+1]-timestamps[i])/frequency for i in range(0,8,2)]
    if frequency<=0 or any(x<0 for x in durations):raise ValueError('Native timestamp readback is invalid')
    result={'schema':SCHEMA,'status':'completed','positions':positions.tolist(),'normals':normals.tolist(),
            'tangents':tangents.tolist(),'bounds':{'min':lower.tolist(),'max':upper.tolist()},
            'receipt':{'input_sha256':checked['input_sha256'],'output_sha256':hashlib.sha256(raw).hexdigest(),
                'build_identity':build,'shader_sha256':file_sha256(shader),'native':native,
                'proof_domains':['actualCPU','native']+(['gpu'] if hardware else []),
                'all_influences_consumed':len(checked['arrays'][2]),'generation':checked['generation'],
                'quantization':checked['quantization'],'stage_seconds':dict(zip(('deformation','triangles','gather','bounds'),durations)),
                'resource_contract':checked['resource_contract'],'resource_admission':admission,'peak_worker_rss_bytes':peak,
                'wall_seconds':time.perf_counter()-started,'input_bytes':len(checked['payload']),'readback_bytes':len(raw)}}
    if output_dir is not None:
        output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
        (output_dir/'input.bin').write_bytes(checked['payload']);(output_dir/'output.bin').write_bytes(raw)
        atomic_json(output_dir/'result.json',result);result['receipt_path']=str(output_dir/'result.json')
    return result
