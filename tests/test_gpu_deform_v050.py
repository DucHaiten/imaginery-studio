"""Analytic controls and real D3D12 readback, with software/hardware domains explicit."""
import copy
import json
import math
import os
from pathlib import Path
import platform
import struct
import subprocess

import numpy as np
import pytest

from imaginery.gpu_deform import prepare,cpu_oracle,execute,probe

ROOT=Path(os.environ.get('IMAGINERY_ROOT',Path(__file__).resolve().parents[1]))
WINDOWS=platform.system()=='Windows'


def plane_request(side=3):
    vertices=[[x/(side-1),y/(side-1),0.] for y in range(side) for x in range(side)]
    faces=[]
    for y in range(side-1):
        for x in range(side-1):
            a=y*side+x;faces.extend([[a,a+1,a+side+1],[a,a+side+1,a+side]])
    matrices=[]
    for bone in range(7):
        matrix=np.eye(4);matrix[0,3]=bone*.13;matrix[2,3]=bone*.07
        matrices.append(matrix.tolist())
    n=len(vertices)
    return {'rest_positions':vertices,'faces':faces,'uv':[v[:2] for v in vertices],
            'bone_rest_world':[np.eye(4).tolist() for _ in range(7)],'bone_pose_world':matrices,
            'influences':{'offsets':[7*x for x in range(n+1)],'joints':list(range(7))*n,'weights':[1/7]*7*n},
            'mesh_generation':19,'expected_mesh_generation':19,'palette_generation':37,'expected_palette_generation':37,
            'require_tangents':True,'backend':'d3d12_warp'}


def test_packed_all_influence_oracle_matches_analytic_translation():
    request=plane_request();prepared=prepare(request);expected=np.asarray(request['rest_positions'])+[.39,0,.21]
    assert np.allclose(cpu_oracle(prepared),expected,atol=1e-7,rtol=0)
    assert len(prepared['arrays'][2])==7*len(expected)
    assert prepared['arrays'][2]['joint'][-1]==6


def test_bind_adapter_and_negative_absolute_morph_have_declared_frames():
    request=plane_request(2)
    mr=np.diag([2.,3.,4.,1.]);mr[:3,3]=[1,-2,.5]
    mp=np.diag([.5,2.,1.,1.]);mp[:3,3]=[-.3,.7,1.2]
    bone=np.eye(4);bone[:3,3]=[.2,.3,.4]
    angle=.37;rotation=np.array([[math.cos(angle),-math.sin(angle),0,0],[math.sin(angle),math.cos(angle),0,0],[0,0,1,0],[0,0,0,1.]])
    request.update(mesh_rest_world=mr.tolist(),mesh_pose_world=mp.tolist(),bone_rest_world=[bone.tolist()]*7,bone_pose_world=[(rotation@bone).tolist()]*7)
    request['morphs']=[{'mode':'absolute','indices':[3],'positions':[[1.,1.,.8]],'weight':-.25}]
    input_points=np.asarray(request['rest_positions']);input_points[3,2]=-.2
    world=(rotation@mr@np.column_stack((input_points,np.ones(4))).T).T
    expected=(np.linalg.inv(mp)@world.T).T[:,:3]
    assert np.allclose(cpu_oracle(prepare(request)),expected,atol=5e-7,rtol=0)


@pytest.mark.parametrize('damage',['late_joint','late_offset','stale_palette','bad_uv','singular_bind','duplicate_sparse'])
def test_bad_complete_inputs_reject_before_worker_lookup(damage,monkeypatch):
    request=plane_request()
    if damage=='late_joint':request['influences']['joints'][-1]=100
    elif damage=='late_offset':request['influences']['offsets'][-1]-=1
    elif damage=='stale_palette':request['palette_generation']-=1
    elif damage=='bad_uv':request['uv']=[[0,0]]*len(request['uv'])
    elif damage=='singular_bind':request['bone_rest_world'][-1][0][0]=0
    else:request['morphs']=[{'indices':[0,0],'positions':[[0,0,0]]*2,'weight':1}]
    def forbidden(_):raise AssertionError('Malformed input reached worker ownership')
    monkeypatch.setattr('imaginery.gpu_deform._worker',forbidden)
    with pytest.raises(ValueError):execute(request,ROOT)


@pytest.mark.skipif(not WINDOWS,reason='Actual Direct3D12 execution requires Windows')
@pytest.mark.parametrize('side',[2,3,17])
def test_native_warp_all_influence_readback_and_partial_groups(side,tmp_path,record_property):
    request=plane_request(side);request['morphs']=[{'mode':'delta','indices':[len(request['rest_positions'])-1],
        'positions':[[.05,-.07,.08]],'weight':-.35}]
    result=execute(request,ROOT,output_dir=tmp_path/'native-readback');expected=cpu_oracle(prepare(request))
    assert np.allclose(result['positions'],expected,atol=2e-6,rtol=0)
    assert result['receipt']['all_influences_consumed']==7*side*side
    assert result['receipt']['native']['hardware_gpu'] is False
    assert result['receipt']['proof_domains']==['actualCPU','native']
    assert result['receipt']['native']['readback_after_fence'] is True
    assert result['receipt']['native']['dispatch_count']==4
    assert all(x>=0 for x in result['receipt']['stage_seconds'].values())
    positions=np.asarray(result['positions']);bounds=result['bounds']
    assert np.all(positions>=bounds['min']) and np.all(positions<=bounds['max'])
    for normal,tangent in zip(result['normals'],result['tangents']):
        assert np.linalg.norm(normal)==pytest.approx(1,abs=1e-6)
        assert np.dot(normal,tangent[:3])==pytest.approx(0,abs=1e-6)
    record_property('physical_gpu_verified',False)
    record_property('native_receipt',result['receipt'])


@pytest.mark.skipif(not WINDOWS,reason='Actual Direct3D12 execution requires Windows')
def test_native_seam_normals_do_not_cross_duplicate_vertex_identity(tmp_path):
    request=plane_request(2)
    request['rest_positions']=[[0,0,0],[1,0,0],[0,1,0],[0,0,0],[0,1,0],[0,0,1]]
    request['faces']=[[0,1,2],[3,4,5]];request['uv']=[[0,0],[1,0],[0,1]]*2
    request['influences']={'offsets':list(range(7)),'joints':[0]*6,'weights':[1.]*6}
    result=execute(request,ROOT,output_dir=tmp_path/'seam')
    assert np.allclose(result['normals'][:3],[[0,0,1]]*3,atol=1e-6)
    assert np.allclose(result['normals'][3:],[[1,0,0]]*3,atol=1e-6)


@pytest.mark.skipif(not WINDOWS,reason='Actual Direct3D12 execution requires Windows')
def test_native_worker_rejects_late_bad_csr_without_output(tmp_path):
    prepared=prepare(plane_request());payload=bytearray(prepared['payload'])
    # Corrupt the last vertex offset in the public binary ABI, bypassing the
    # Python admission intentionally to exercise the native trust boundary.
    offset=48+16*prepared['vertex_count']+4*prepared['vertex_count']
    struct.pack_into('<I',payload,offset,4000000)
    source=tmp_path/'invalid.bin';target=tmp_path/'must-not-exist.bin';source.write_bytes(payload)
    result=subprocess.run([str(ROOT/'runtime/bin/imaginery-gpu-deform.exe'),str(source),str(target),str(ROOT/'app/imaginery/shaders/deform.hlsl'),'d3d12_warp'],capture_output=True,text=True,timeout=30)
    assert result.returncode!=0 and not target.exists()
    assert 'CSR' in result.stderr


@pytest.mark.skipif(not WINDOWS,reason='Physical GPU verification requires the actual Windows device')
def test_physical_gpu_backend_never_substitutes_warp(tmp_path,record_property):
    observed=probe(ROOT);record_property('observed_adapters',observed['adapters'])
    request=plane_request(17);request['backend']='d3d12'
    hardware=[x for x in observed['adapters'] if x['hardware_gpu']]
    if not hardware:
        with pytest.raises(RuntimeError,match='No physical'):execute(request,ROOT)
        record_property('physical_gpu_verified',False)
        return
    result=execute(request,ROOT,output_dir=tmp_path/'hardware')
    assert result['receipt']['native']['hardware_gpu'] is True
    assert 'gpu' in result['receipt']['proof_domains']
    assert np.allclose(result['positions'],cpu_oracle(prepare(request)),atol=3e-6,rtol=0)
    record_property('physical_gpu_verified',True);record_property('native_receipt',result['receipt'])


@pytest.mark.skipif(not WINDOWS,reason='Actual physical GPU positive requires a Windows GPU')
def test_actual_hardware_gpu_positive_is_required_separately(tmp_path,record_property):
    observed=probe(ROOT)
    if not any(x['hardware_gpu'] for x in observed['adapters']):
        pytest.skip('Physical GPU is unavailable; WARP results do not close the required GPU domain')
    request=plane_request(17);request['backend']='d3d12'
    result=execute(request,ROOT,output_dir=tmp_path/'physical-positive')
    assert result['receipt']['native']['hardware_gpu'] is True
    assert result['receipt']['proof_domains']==['actualCPU','native','gpu']
    assert np.allclose(result['positions'],cpu_oracle(prepare(request)),atol=3e-6,rtol=0)
    record_property('physical_gpu_verified',True);record_property('native_receipt',result['receipt'])
